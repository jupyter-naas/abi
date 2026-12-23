'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { officeApiError, officeErrorText } from '@/components/office/office-page';
import { officeExportError } from '@/components/office/office-export';
import { useNavText } from '@/components/shell/nav-registry';
import { Loader2 } from 'lucide-react';
import { MonacoEditor } from '@/components/monaco/monaco-editor';
import { Header } from '@/components/shell/header';
import {
  isSlidesTypingTarget,
  SlidesMenuBar,
  type SlidesEditorMode,
} from '@/components/slides/slides-menu-bar';
import { SlidesPreviewFrame } from '@/components/slides/slides-preview-frame';
import { downloadOfficeHtml as downloadSlidesHtml, resolveSlidesPreviewAssets } from '@/components/office/office-assets';
import {
  clampSlideIndex,
  deleteSlide,
  parseSlidesOutline,
  reorderSlides,
} from '@/components/slides/slides-outline';
import {
  changedSlots,
  commitTyped,
  duplicateSlideOf,
  fillRequired,
  indexLayouts,
  layoutChangeSummary,
  needsPicture,
  newItem,
  reportMarks,
  slotEditState,
  unplacedViolations,
  valueSummary,
  type StarterWords,
} from '@/components/slides/slides-editor-model';
import { SlidesLayoutGallery, useLayoutName } from '@/components/slides/slides-layout-gallery';
import { SlidesPictureDialog } from '@/components/slides/slides-picture-dialog';
import { SlidesSlotBar } from '@/components/slides/slides-slot-bar';
import type { SlotTarget } from '@/components/slides/slides-slot-bridge';
import { SlidesStatusBar } from '@/components/office/office-status-bar';
import { OfficeReadFooter, OfficeReadPage } from '@/components/office/office-read';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { OfficeCreateLoader } from '@/components/office/office-create-loader';
import {
  clearOfficeCreate,
  pushOfficeCreate,
  useOfficeCreateStore,
} from '@/components/office/office-create-state';
import { openSlidesAgentPane, slidesApiErrorMessage } from '@/lib/create-slides-project';
import {
  downloadSlidesExport,
  exportSlidesDeck,
  SlidesExportError,
  slidesExportsFilesHref,
  type SlidesExportFormat,
} from '@/lib/slides-exports';
import {
  DeckConflictError,
  DeckRejectedError,
  failingSlides,
  insertDeckSlide,
  previewDeckDocument,
  previewLayoutChange,
  publishDeck,
  readDeckDocument,
  readDeckHtml,
  readLayoutGallery,
  saveDeckDocument,
  setSlot,
  type DeckDocument,
  type DeckMutation,
  type DeckPicture,
  type DeckReport,
  type LayoutChange,
  type LayoutEntry,
} from '@/lib/slides-deck';
import { createOfficeSaveQueue, type OfficeSaveQueue } from '@/lib/office-save-queue';
import { useConfirm } from '@/components/ui/dialogs';
import type { MenuEntry } from '@/components/ui/menu';
import { authFetch } from '@/stores/auth';
import {
  SLIDES_DECK_UPDATED_EVENT,
  useSlidesStore,
  type SlidesDeckUpdatedDetail,
} from '@/stores/slides';
import { cn } from '@/lib/utils';

/** What a slide change did, for the status line (`slides.page.mutation`). */
type MutationAction = 'moved' | 'inserted' | 'duplicated' | 'deleted';

/** A picture asked for: an image slot of the open slide, or the one a new slide needs. */
type PictureAsk = { slot: string; value: DeckPicture | null; insert?: LayoutEntry };

type SavedDeck = { document: DeckDocument; commitSha: string };

const pretty = (document: DeckDocument | null) => (document ? `${JSON.stringify(document, null, 2)}\n` : '');

/** The slides' order and the sections' values: what the agenda and the tab bars are drawn from. */
function structureKey(document: DeckDocument | null): string {
  if (!document) return '';
  return JSON.stringify(
    document.slides.map((s) => (s.layout === 'section' || s.layout === 'agenda' ? [s.id, s.layout, s.slots] : [s.id, s.layout])),
  );
}

/**
 * The Slides editor (#2207). A deck on layouts is `deck.json`: its slots are typed in place in the
 * preview, its structure changed from the menus and the bar over the preview, and every change is
 * saved through the one checked write path on the version it read; a save the checks refuse shows
 * its report on the slides. A deck made before layouts is read-only. A phone reads.
 */
export default function SlidesEditorPage() {
  const { confirm, dialog: confirmDialog } = useConfirm();
  const t = useTranslations('documents.office.page');
  const tk = useTranslations('slides.page');
  const tm = useTranslations('slides.menu');
  const te = useTranslations('slides.editor');
  const tc = useTranslations('common');
  const text = useText();
  const nav = useNavText();
  const layoutName = useLayoutName();
  const params = useParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const slug = typeof params?.slug === 'string' ? params.slug : '';
  const setSelectedSlug = useSlidesStore((s) => s.setSelectedSlug);
  const setSelectedTitle = useSlidesStore((s) => s.setSelectedTitle);
  const selectedIndex = useSlidesStore((s) => s.selectedIndex);
  const setSelectedIndex = useSlidesStore((s) => s.setSelectedIndex);
  const setSlideCount = useSlidesStore((s) => s.setSlideCount);
  const setFilmstrip = useSlidesStore((s) => s.setFilmstrip);
  const setReorderOpenDeck = useSlidesStore((s) => s.setReorderOpenDeck);
  const setEditorMode = useSlidesStore((s) => s.setEditorMode);
  const setDeckRepo = useSlidesStore((s) => s.setDeckRepo);
  const setDeckDirty = useSlidesStore((s) => s.setDeckDirty);
  const refreshToken = useSlidesStore((s) => s.refreshToken);
  const agentWriting = useSlidesStore((s) => s.agentWriting);
  // A phone reads the deck; editing, and so the agent pane, are a computer's (D1).
  const isPhone = useIsMobile();

  const [title, setTitle] = useState(slug);
  // The render: of deck.json (every slot drawn, for editing), or a deck made before layouts.
  const [html, setHtml] = useState('');
  const [document, setDocument] = useState<DeckDocument | null>(null);
  // A deck without deck.json (made before layouts, or before the workspace repository).
  const [readOnly, setReadOnly] = useState(false);
  const [layouts, setLayouts] = useState<LayoutEntry[]>([]);
  const [samples, setSamples] = useState('');
  const [report, setReport] = useState<DeckReport | null>(null);
  const [dirty, setDirty] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [mutating, setMutating] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const [status, setStatus] = useState<Text | null>(null);
  const [mode, setMode] = useState<SlidesEditorMode>('preview');
  const [code, setCode] = useState('');
  const [codeError, setCodeError] = useState<Text | null>(null);
  const [selection, setSelection] = useState<SlotTarget | null>(null);
  const [focus, setFocus] = useState<SlotTarget | null>(null);
  const [gallery, setGallery] = useState<'insert' | 'change' | null>(null);
  const [picture, setPicture] = useState<PictureAsk | null>(null);
  const creating = useOfficeCreateStore((s) => s.kind === 'deck');
  const documentRef = useRef<DeckDocument | null>(null);
  const baseRef = useRef('');
  const renderedRef = useRef('');
  const editingRef = useRef(false);
  const pendingRenderRef = useRef<DeckDocument | null>(null);
  const changeRef = useRef<{ layout: string; change: LayoutChange } | null>(null);
  const dirtyRef = useRef(false);
  const loadGenRef = useRef(0);
  const renderGenRef = useRef(0);
  const skipTokenEffectRef = useRef(true);
  const saveRef = useRef<() => Promise<boolean>>(async () => true);
  const saveQueueRef = useRef<OfficeSaveQueue<SavedDeck> | null>(null);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  const openGalleryRef = useRef<() => void>(() => {});
  const deleteSelectedSlideRef = useRef<() => void>(() => {});

  const onLayouts = Boolean(document) && !readOnly;
  const layoutIndex = useMemo(() => indexLayouts(layouts), [layouts]);
  const words: StarterWords = useMemo(
    () => ({
      title: (number) => te('starter.title', { number }),
      text: te('starter.text'),
      heading: te('starter.heading'),
      figure: te('starter.figure'),
      caption: te('starter.caption'),
      item: (number) => te('starter.item', { number }),
    }),
    [te],
  );

  useEffect(() => {
    if (!slug || isPhone) return;
    openSlidesAgentPane({ slug });
  }, [slug, isPhone]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [slug, setSelectedIndex]);

  useEffect(() => {
    dirtyRef.current = dirty;
    setDeckDirty(dirty);
  }, [dirty, setDeckDirty]);

  useEffect(() => {
    return () => {
      useSlidesStore.getState().setDeckDirty(false);
      useSlidesStore.getState().setDeckRepo(null);
    };
  }, []);

  /** The document the editor holds now; `saved`: it matches the server's. */
  const adopt = useCallback((next: DeckDocument | null, { saved = false }: { saved?: boolean } = {}) => {
    documentRef.current = next;
    setDocument(next);
    if (saved) {
      saveQueueRef.current?.load(next ? JSON.stringify(next) : '');
      setDirty(false);
    }
  }, []);

  const showHtml = useCallback((next: string, rendered: DeckDocument | null) => {
    renderedRef.current = structureKey(rendered);
    setHtml(next);
  }, []);

  /** A draft rendered as it is; while a box is typed in, the render waits for it to be left. */
  const renderDraft = useCallback(
    async (next: DeckDocument) => {
      if (editingRef.current) {
        pendingRenderRef.current = next;
        return;
      }
      pendingRenderRef.current = null;
      const gen = ++renderGenRef.current;
      try {
        const rendered = await previewDeckDocument(workspaceId, slug, next);
        if (gen === renderGenRef.current) showHtml(rendered, next);
      } catch (e) {
        setError(officeErrorText(e));
      }
    },
    [workspaceId, slug, showHtml],
  );

  const loadDeck = useCallback(
    async (opts?: { quiet?: boolean }) => {
      if (!workspaceId || !slug) return;
      const quiet = Boolean(opts?.quiet);
      const gen = ++loadGenRef.current;
      if (quiet) setRefreshing(true);
      else setLoading(true);
      setError(null);
      try {
        const projRes = await authFetch(
          `/api/slides/projects/${encodeURIComponent(slug)}?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
          { cache: 'no-store' },
        );
        if (!projRes.ok) {
          const body = (await projRes.json().catch(() => ({}))) as { detail?: unknown };
          throw officeApiError(slidesApiErrorMessage(body.detail, ''), msg('documents.office.page.loadFailed', { noun: 'deck' }));
        }
        const proj = (await projRes.json()) as {
          title: string;
          branch: string;
          repo_id?: string | null;
          read_only?: boolean;
          legacy?: boolean;
        };
        const before = Boolean(proj.read_only || proj.legacy);
        let next: DeckDocument | null = null;
        let rendered: string;
        if (before) {
          rendered = (await readDeckHtml(workspaceId, slug, false)).html;
        } else {
          const [read, deck] = await Promise.all([
            readDeckDocument(workspaceId, slug),
            readDeckHtml(workspaceId, slug, !isPhone),
          ]);
          next = read.document;
          rendered = deck.html;
          baseRef.current = read.commitSha;
          if (!isPhone) {
            void readLayoutGallery(workspaceId, slug)
              .then((found) => {
                if (gen !== loadGenRef.current) return;
                setLayouts(found.layouts);
                setSamples(found.html);
              })
              .catch((e) => setError(officeErrorText(e)));
          }
        }
        if (gen !== loadGenRef.current) return;
        setTitle(proj.title);
        setReadOnly(before);
        setReport(null);
        adopt(next, { saved: true });
        setCode(next ? pretty(next) : rendered);
        setCodeError(null);
        showHtml(rendered, next);
        setSelectedIndex(
          clampSlideIndex(useSlidesStore.getState().selectedIndex, parseSlidesOutline(rendered).length),
        );
        setSelectedSlug(slug);
        setSelectedTitle(proj.title);
        // The deck's repository and branch, as the API names them (#2209).
        setDeckRepo({ repoId: proj.repo_id ?? null, branch: proj.branch });
        if (quiet) setStatus(msg('documents.office.page.refreshed', { noun: 'deck', source: 'forgejo' }));
        // A quiet refresh of the page File → New left must not end that create.
        if (!quiet) clearOfficeCreate();
      } catch (e) {
        if (gen !== loadGenRef.current) return;
        if (!quiet) clearOfficeCreate();
        setError(officeErrorText(e));
      } finally {
        if (gen === loadGenRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [workspaceId, slug, isPhone, adopt, showHtml, setSelectedSlug, setSelectedTitle, setDeckRepo, setSelectedIndex],
  );

  const refresh = useCallback(async () => {
    if (dirtyRef.current) {
      const ok = await confirm({
        title: t('discardTitle'),
        description: t('discardDescription'),
        confirmLabel: tc('refresh'),
      });
      if (!ok) return;
    }
    await loadDeck({ quiet: true });
  }, [loadDeck, confirm, t, tc]);

  useEffect(() => {
    void loadDeck({ quiet: false });
  }, [loadDeck]);

  // Auto-refresh when Abi (or store) bumps refreshToken after a slides write tool.
  useEffect(() => {
    if (skipTokenEffectRef.current) {
      skipTokenEffectRef.current = false;
      return;
    }
    if (!refreshToken) return;
    if (dirtyRef.current) {
      setStatus(msg('documents.office.page.updatedOnServer', { noun: 'deck' }));
      return;
    }
    void loadDeck({ quiet: true });
  }, [refreshToken, loadDeck]);

  useEffect(() => {
    const onUpdated = (event: Event) => {
      const detail = (event as CustomEvent<SlidesDeckUpdatedDetail>).detail;
      if (detail?.slug && detail.slug !== slug) return;
      useSlidesStore.getState().requestDeckRefresh(detail?.slug ?? slug);
    };
    window.addEventListener(SLIDES_DECK_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(SLIDES_DECK_UPDATED_EVENT, onUpdated);
  }, [slug]);

  useEffect(() => {
    setEditorMode(mode);
  }, [mode, setEditorMode]);

  // One save queue per deck: switching decks or unmounting makes in-flight saves stale. Every
  // save is deck.json through the one checked write path, on the version it started from.
  useEffect(() => {
    if (!workspaceId || !slug) return;
    const queue = createOfficeSaveQueue(async (content: string): Promise<SavedDeck> => {
      const saved = await saveDeckDocument(workspaceId, slug, JSON.parse(content) as DeckDocument, baseRef.current);
      baseRef.current = saved.commitSha;
      return saved;
    });
    saveQueueRef.current = queue;
    setSaving(false);
    return () => {
      queue.dispose();
      if (saveQueueRef.current === queue) saveQueueRef.current = null;
    };
  }, [workspaceId, slug]);

  /** Save what is not saved yet; true once nothing is left unsaved. */
  const save = useCallback(async (): Promise<boolean> => {
    const queue = saveQueueRef.current;
    if (!queue || !documentRef.current || !queue.isDirty()) return true;
    setSaving(true);
    setError(null);
    setStatus(msg('slides.editor.saving'));
    const outcome = await queue.save();
    if (outcome.status === 'stale' || queue !== saveQueueRef.current) return false;
    setSaving(queue.isSaving());
    setDirty(queue.isDirty());
    if (outcome.status === 'saved') {
      setReport(null);
      setStatus(
        msg('documents.office.page.saved', {
          sha: outcome.result.commitSha ? outcome.result.commitSha.slice(0, 7) : 'none',
          newer: outcome.dirty ? 'yes' : 'no',
        }),
      );
      if (!outcome.dirty) {
        // The write path keeps the agenda in step with the sections: take what it saved.
        const saved = outcome.result.document;
        const changed = JSON.stringify(saved) !== JSON.stringify(documentRef.current);
        if (changed) {
          adopt(saved, { saved: true });
          setCode(pretty(saved));
        }
        if (changed || structureKey(saved) !== renderedRef.current) void renderDraft(saved);
      }
      return !outcome.dirty;
    }
    if (outcome.status === 'failed') {
      const failure = outcome.error;
      if (failure instanceof DeckRejectedError) {
        setReport(failure.report);
        setStatus(null);
      } else if (failure instanceof DeckConflictError) {
        // Another writer (the agent, a colleague) saved first: the latest version, calmly.
        await loadDeck({ quiet: true });
        setStatus(msg('slides.editor.conflict'));
      } else {
        setStatus(null);
        setError(officeErrorText(failure));
      }
      return false;
    }
    setStatus(null);
    return true;
  }, [adopt, renderDraft, loadDeck]);

  useEffect(() => {
    saveRef.current = save;
  }, [save]);
  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  /** A change made here: kept, drawn when it moves boxes, and saved. */
  const applyLocal = useCallback(
    (next: DeckDocument, { render = false, focusOn = null }: { render?: boolean; focusOn?: SlotTarget | null } = {}) => {
      adopt(next);
      saveQueueRef.current?.edit(JSON.stringify(next));
      setDirty(true);
      setCode(pretty(next));
      if (render) {
        setFocus(focusOn);
        void renderDraft(next);
      }
      void saveRef.current();
    },
    [adopt, renderDraft],
  );

  const onSlotCommit = useCallback(
    (target: SlotTarget, value: string | string[]) => {
      const current = documentRef.current;
      if (!current) return;
      const next = commitTyped(current, target, value);
      if (JSON.stringify(next) === JSON.stringify(current)) return;
      applyLocal(next);
    },
    [applyLocal],
  );

  const onSlotSelect = useCallback(
    (target: SlotTarget | null, editing: boolean) => {
      editingRef.current = editing;
      if (target) {
        setSelection(target.slot ? target : null);
        const index = documentRef.current?.slides.findIndex((s) => s.id === target.slide) ?? -1;
        if (index >= 0 && index !== useSlidesStore.getState().selectedIndex) setSelectedIndex(index);
      }
      if (!editing && pendingRenderRef.current) void renderDraft(pendingRenderRef.current);
    },
    [renderDraft, setSelectedIndex],
  );

  // File → Show exports in Files: the deck's exports, kept by the server in the
  // workspace drive (operations/slides/<deck>/).
  const showExports = useCallback(() => {
    if (!workspaceId || !slug) return;
    router.push(slidesExportsFilesHref(workspaceId, slug));
  }, [router, workspaceId, slug]);

  // ⌘/Ctrl+S Save, ⌘/Ctrl+R Refresh (intercept browser reload), ⌘/Ctrl+M a new slide.
  // Delete removes the slide when not typing.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      if (!mod) {
        if (event.key === 'Delete' && !isSlidesTypingTarget(event.target)) {
          event.preventDefault();
          deleteSelectedSlideRef.current();
        }
        return;
      }
      const key = event.key.toLowerCase();
      if (key === 's') {
        event.preventDefault();
        event.stopPropagation();
        void saveRef.current();
        return;
      }
      if (key === 'r') {
        event.preventDefault();
        event.stopPropagation();
        void refreshRef.current();
        return;
      }
      if (key === 'm') {
        event.preventDefault();
        openGalleryRef.current();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, []);

  const exportLegacyHtml = async () => {
    if (!html) {
      setError(msg('documents.office.page.emptyExport', { noun: 'deck' }));
      return;
    }
    try {
      const inlined = await resolveSlidesPreviewAssets(html, workspaceId, slug);
      downloadSlidesHtml(`${slug || 'deck'}.html`, inlined);
      setStatus(msg('documents.office.page.downloadedHtml'));
    } catch (e) {
      setError(officeExportError(e, 'HTML'));
    }
  };

  // Exports are made on the server from deck.json and kept in the workspace Files
  // (#2208); the browser downloads what was kept. What is not saved yet is saved first.
  const exportDeck = async (format: SlidesExportFormat) => {
    const label = format === 'pptx' ? 'PPTX' : format === 'pdf' ? 'PDF' : 'HTML';
    if (!(await saveRef.current())) return;
    setExporting(true);
    setError(null);
    setStatus(msg('slides.page.exporting', { format: label }));
    try {
      const stored = await exportSlidesDeck(workspaceId, slug, format);
      await downloadSlidesExport(workspaceId, slug, stored);
      const differences = stored.parity && stored.parity.passed === false;
      setStatus(
        msg(differences ? 'slides.page.exportedWithDifferences' : 'slides.page.exported', {
          format: label,
          version: stored.version,
        }),
      );
    } catch (e) {
      if (format === 'html' && e instanceof SlidesExportError && e.status === 409) {
        // A deck made before layouts: its HTML as it is, from the browser.
        await exportLegacyHtml();
        return;
      }
      setStatus(null);
      setError(officeExportError(e, label));
    } finally {
      setExporting(false);
    }
  };

  // File → Publish: the deck as saved onto the workspace repository's default branch.
  const publish = async () => {
    if (!(await saveRef.current())) return;
    setError(null);
    try {
      await publishDeck(workspaceId, slug);
      setStatus(msg('slides.editor.published'));
    } catch (e) {
      setError(officeErrorText(e));
    }
  };

  const slides = useMemo(() => parseSlidesOutline(html), [html]);
  const slideCount = document ? document.slides.length : slides.length;
  const currentIndex = clampSlideIndex(selectedIndex, slideCount);
  const currentSlide = document?.slides[currentIndex] ?? null;
  const currentLayout = currentSlide ? layoutIndex[currentSlide.layout] ?? null : null;

  // Publish the slide count so the chat pane can tell Abi "slide N of M".
  useEffect(() => {
    setSlideCount(slideCount);
  }, [slideCount, setSlideCount]);

  /** A structure action of the server (insert, delete, reorder), what is unsaved saved first. */
  const applyMutation = useCallback(
    async (run: () => Promise<DeckMutation>, action: MutationAction) => {
      if (!workspaceId || !slug) return;
      if (dirtyRef.current && !(await saveRef.current())) {
        const ok = await confirm({
          title: t('replaceCodeTitle'),
          description: t('replaceCodeDescription', { noun: 'deck' }),
          confirmLabel: tc('continue'),
        });
        if (!ok) return;
      }
      setMutating(true);
      setError(null);
      setStatus(null);
      try {
        const result = await run();
        if (result.document) {
          adopt(result.document, { saved: true });
          setCode(pretty(result.document));
        }
        if (result.commit_sha) baseRef.current = result.commit_sha;
        if (result.html) showHtml(result.html, result.document ?? null);
        setReport(null);
        setSelectedIndex(result.section_index);
        setStatus(msg('slides.page.mutation', { action, index: result.section_index + 1, count: result.section_count }));
      } catch (e) {
        if (e instanceof DeckRejectedError) setReport(e.report);
        else setError(officeErrorText(e));
      } finally {
        setMutating(false);
      }
    },
    [workspaceId, slug, setSelectedIndex, confirm, t, tc, adopt, showHtml],
  );

  useEffect(() => {
    if (!workspaceId || !slug) {
      setFilmstrip(null);
      return;
    }
    setFilmstrip({
      workspaceId,
      slug,
      html,
      disabled: mutating || loading || !html || readOnly,
      failing: failingSlides(report),
    });
  }, [workspaceId, slug, html, mutating, loading, readOnly, report, setFilmstrip]);

  useEffect(() => {
    setReorderOpenDeck((fromIndex, toIndex) => {
      if (fromIndex === toIndex || readOnly) return;
      void applyMutation(() => reorderSlides(workspaceId, slug, fromIndex, toIndex), 'moved');
    });
  }, [workspaceId, slug, applyMutation, setReorderOpenDeck, readOnly]);

  useEffect(() => {
    return () => {
      setFilmstrip(null);
      setReorderOpenDeck(null);
      setSlideCount(0);
    };
  }, [setFilmstrip, setReorderOpenDeck, setSlideCount]);

  const slideActionsDisabled = mutating || loading || !onLayouts;

  // --- Insert, duplicate, delete, change layout -------------------------------------------

  const insertLayout = (layout: LayoutEntry, picked?: DeckPicture) => {
    const current = documentRef.current;
    if (!current) return;
    const pictureSlot = needsPicture(layout);
    setGallery(null);
    if (pictureSlot && !picked) {
      setPicture({ slot: pictureSlot, value: null, insert: layout });
      return;
    }
    const slots = fillRequired(layout, pictureSlot && picked ? { [pictureSlot]: picked } : {}, current, layoutIndex, words);
    const after = current.slides.length ? currentIndex : -1;
    void applyMutation(() => insertDeckSlide(workspaceId, slug, after, layout.id, slots), 'inserted');
  };

  const openGallery = () => {
    if (slideActionsDisabled) return;
    setGallery('insert');
  };
  openGalleryRef.current = openGallery;

  const duplicateSelectedSlide = () => {
    const current = documentRef.current;
    if (slideActionsDisabled || !current || !currentSlide) return;
    const next = duplicateSlideOf(current, currentSlide.id, currentLayout);
    applyLocal(next, { render: true });
    setSelectedIndex(currentIndex + 1);
    setStatus(msg('slides.page.mutation', { action: 'duplicated', index: currentIndex + 2, count: next.slides.length }));
  };

  const deleteSelectedSlide = async () => {
    if (slideActionsDisabled || slideCount <= 1) return;
    if (!(await confirm({ title: tk('deleteConfirm') }))) return;
    void applyMutation(() => deleteSlide(workspaceId, slug, currentIndex), 'deleted');
  };
  deleteSelectedSlideRef.current = () => void deleteSelectedSlide();

  const openChangeLayout = async () => {
    if (slideActionsDisabled || !currentSlide) return;
    // The mapping is read from the saved deck: what is unsaved is saved first.
    if (dirtyRef.current && !(await saveRef.current())) return;
    changeRef.current = null;
    setGallery('change');
  };

  const previewChange = async (layout: LayoutEntry) => {
    const slide = documentRef.current?.slides[currentIndex];
    const change = await previewLayoutChange(workspaceId, slug, currentIndex, layout.id);
    changeRef.current = { layout: layout.id, change };
    const summary = slide ? layoutChangeSummary(slide, change) : { kept: [], moved: [], dropped: [] };
    return { ...summary, droppedValues: summary.dropped.map((name) => valueSummary(slide?.slots[name])) };
  };

  // The server's mapping (`change_layout`), then the slide's required values filled, through the
  // one write path: a picture the new layout needs and lacks shows on the slide, to be picked.
  const applyChange = (layout: LayoutEntry) => {
    const current = documentRef.current;
    const slide = current?.slides[currentIndex];
    const planned = changeRef.current;
    setGallery(null);
    if (!current || !slide || !planned || planned.layout !== layout.id) return;
    const slots = fillRequired(layout, changedSlots(slide, planned.change), current, layoutIndex, words);
    const next: DeckDocument = {
      ...current,
      slides: current.slides.map((s) => (s.id === slide.id ? { ...s, layout: layout.id, slots } : s)),
    };
    applyLocal(next, { render: true });
    setStatus(msg('slides.editor.layoutChanged'));
  };

  const choosePicture = (chosen: DeckPicture) => {
    const ask = picture;
    setPicture(null);
    if (!ask) return;
    if (ask.insert) {
      insertLayout(ask.insert, chosen);
      return;
    }
    const current = documentRef.current;
    const slide = current?.slides[currentIndex];
    if (!current || !slide) return;
    applyLocal(setSlot(current, slide.id, ask.slot, chosen), { render: true });
  };

  // --- Code: deck.json, checked like any save -----------------------------------------------

  const onCodeChange = (value: string) => {
    setCode(value);
    if (!onLayouts) return;
    try {
      const parsed = JSON.parse(value) as DeckDocument;
      if (!parsed || typeof parsed !== 'object' || !Array.isArray(parsed.slides)) {
        setCodeError(msg('slides.editor.invalidJson', { detail: 'slides' }));
        return;
      }
      setCodeError(null);
      adopt(parsed);
      saveQueueRef.current?.edit(JSON.stringify(parsed));
      setDirty(true);
    } catch (e) {
      setCodeError(msg('slides.editor.invalidJson', { detail: (e as Error).message }));
    }
  };

  const changeMode = (next: SlidesEditorMode) => {
    if (next === mode) return;
    if (next === 'preview' && onLayouts && dirtyRef.current && documentRef.current) {
      void renderDraft(documentRef.current);
    }
    setMode(next);
  };

  // --- what the preview may edit, and the report ------------------------------------------

  const placeholders = useMemo(() => {
    const keys = ['title', 'subtitle', 'lead', 'text', 'bullets', 'heading', 'figure', 'caption', 'image', 'items', 'tree', 'field'] as const;
    return Object.fromEntries(keys.map((key) => [key, te(`placeholder.${key}`)]));
  }, [te]);
  const slotEdit = useMemo(
    () => (onLayouts && document && layouts.length ? slotEditState(document, layoutIndex, placeholders) : null),
    [onLayouts, document, layouts.length, layoutIndex, placeholders],
  );
  const marks = useMemo(() => reportMarks(report, document), [report, document]);
  const unplaced = useMemo(() => unplacedViolations(report, document), [report, document]);

  const slideMenu: MenuEntry[] = [
    { id: 'change-layout', label: tm('changeLayout'), disabled: slideActionsDisabled, onSelect: () => void openChangeLayout() },
    { id: 'duplicate', label: tm('duplicateSlide'), disabled: slideActionsDisabled, onSelect: duplicateSelectedSlide },
    { id: 'sep', kind: 'separator' },
    {
      id: 'delete',
      label: tm('deleteSlide'),
      destructive: true,
      disabled: slideActionsDisabled || slideCount <= 1,
      onSelect: () => void deleteSelectedSlide(),
    },
  ];

  const menuBar = (
    <SlidesMenuBar
      onNewPresentation={() => {
        pushOfficeCreate(router, 'deck', workspaceId);
      }}
      newDisabled={creating}
      onCommit={() => void save()}
      commitDisabled={saving || !dirty || loading || readOnly}
      onPublish={() => void publish()}
      publishDisabled={loading || !onLayouts || saving}
      onShowExports={showExports}
      onExportPdf={() => void exportDeck('pdf')}
      onExportPptx={() => void exportDeck('pptx')}
      onExportHtml={() => void exportDeck('html')}
      exportDisabled={exporting || loading}
      onInsertSlide={openGallery}
      insertSlideDisabled={slideActionsDisabled}
      onDuplicateSlide={duplicateSelectedSlide}
      duplicateSlideDisabled={slideActionsDisabled || !slideCount}
      onDeleteSlide={() => void deleteSelectedSlide()}
      deleteSlideDisabled={slideActionsDisabled || slideCount <= 1}
      onChangeLayout={() => void openChangeLayout()}
      changeLayoutDisabled={slideActionsDisabled || !currentSlide}
      mode={mode}
      onModeChange={changeMode}
      onRefresh={() => void refresh()}
      refreshDisabled={loading || refreshing}
      trailing={
        status || dirty || saving || exporting || refreshing ? (
          <div className="ms-2 flex items-center gap-2 border-s border-border ps-2">
            {status && (
              <span className="max-w-[28rem] truncate text-xs text-muted-foreground" title={text(status)}>
                {text(status)}
              </span>
            )}
            {dirty && !saving && <span className="text-xs text-amber-600">{t('unsaved')}</span>}
            {(saving || exporting || refreshing) && (
              <Loader2 size={14} className="animate-spin text-muted-foreground" />
            )}
          </div>
        ) : null
      }
    />
  );

  if (creating) {
    return (
      <div className="flex h-full flex-col">
        <Header title={tk('newPresentation')} nav={menuBar} />
        {confirmDialog}
        <OfficeCreateLoader kind="deck" phase="creating" />
        <SlidesStatusBar />
      </div>
    );
  }

  if (isPhone) {
    return (
      <OfficeReadPage title={title} loading={loading} loader={<OfficeCreateLoader kind="deck" phase="opening" />} error={error}>
        <SlidesPreviewFrame
          read
          html={html}
          workspaceId={workspaceId}
          slug={slug}
          footer={<OfficeReadFooter noun="deck" />}
        />
      </OfficeReadPage>
    );
  }

  if (loading) {
    return (
      <div className="flex h-full flex-col">
        <Header title={title || nav.label('slides')} nav={menuBar} />
        {confirmDialog}
        <OfficeCreateLoader kind="deck" phase="opening" />
        <SlidesStatusBar />
      </div>
    );
  }

  const reportLine =
    report && report.violations.length ? (
      <button
        type="button"
        className="truncate text-xs text-destructive hover:underline"
        data-testid="slides-report-summary"
        onClick={() => {
          // The first slide the report flags, in the preview and the filmstrip.
          const first = failingSlides(report)[0];
          const index = document?.slides.findIndex((s) => s.id === first) ?? -1;
          if (index >= 0) setSelectedIndex(index);
        }}
      >
        {te('rejected', { count: report.violations.length })}
      </button>
    ) : null;

  return (
    <div className="flex h-full flex-col">
      <Header title={title} subtitle={tk('subtitle')} nav={menuBar} />
      {confirmDialog}

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      {unplaced.length > 0 && mode === 'preview' && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600" role="alert">
          {te('rejectedElsewhere', { messages: unplaced.join(' · ') })}
        </div>
      )}

      {agentWriting && (
        <div className="border-b border-workspace-accent/20 bg-workspace-accent-10 px-4 py-2 text-xs text-foreground">
          {tk('agentWriting')}
        </div>
      )}

      {readOnly && (
        <div className="border-b border-border/60 bg-muted/40 px-4 py-2 text-xs text-muted-foreground" data-testid="slides-read-only">
          {te('legacy')}
        </div>
      )}

      {onLayouts && mode === 'preview' && (
        <SlidesSlotBar
          document={document as DeckDocument}
          slide={currentSlide}
          index={currentIndex}
          layout={currentLayout}
          layoutName={currentLayout ? layoutName(currentLayout) : currentSlide?.layout ?? ''}
          selection={selection}
          disabled={mutating}
          newItem={(slot, number) => (currentLayout ? newItem(currentLayout, slot, number, words) : {})}
          onChange={(next, focusOn) => applyLocal(next, { render: true, focusOn })}
          onPicture={(slot, value) => setPicture({ slot, value })}
          slideMenu={slideMenu}
          trailing={reportLine}
        />
      )}

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="relative min-h-0 flex-1">
          {/* Keep the iframe mounted so the live preview stays warm. */}
          <div
            className={cn('absolute inset-0', mode !== 'preview' && 'invisible pointer-events-none')}
            aria-hidden={mode !== 'preview'}
          >
            <SlidesPreviewFrame
              html={html}
              workspaceId={workspaceId}
              slug={slug}
              selectedIndex={currentIndex}
              onSelectedIndexChange={setSelectedIndex}
              slotEdit={slotEdit}
              report={marks}
              focus={focus}
              onSlotCommit={onSlotCommit}
              onSlotSelect={onSlotSelect}
            />
          </div>

          {mode === 'code' && (
            <div className="absolute inset-0 flex min-h-0 flex-col">
              <div className="min-h-0 flex-1">
                <MonacoEditor
                  height="100%"
                  language={onLayouts ? 'json' : 'html'}
                  theme="vs-dark"
                  value={code}
                  onChange={(value) => onCodeChange(value ?? '')}
                  onMount={(editor, monaco) => {
                    // Override Monaco save / browser-reload chords for Slides.
                    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () => {
                      void saveRef.current();
                    });
                    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyR, () => {
                      void refreshRef.current();
                    });
                  }}
                  options={{
                    minimap: { enabled: false },
                    fontSize: 13,
                    wordWrap: 'on',
                    automaticLayout: true,
                    readOnly: !onLayouts,
                  }}
                />
              </div>
              {codeError || (report && report.violations.length) ? (
                <div
                  className="max-h-40 shrink-0 overflow-auto border-t border-red-500/30 bg-red-500/5 px-4 py-2 text-xs text-red-600"
                  data-testid="slides-code-report"
                  role="alert"
                >
                  {codeError ? (
                    text(codeError)
                  ) : (
                    <>
                      <p className="font-medium">{te('codeRejected')}</p>
                      <ul className="mt-1 list-disc pl-4">
                        {report?.violations.map((v, i) => <li key={i}>{v.message}</li>)}
                      </ul>
                    </>
                  )}
                </div>
              ) : null}
            </div>
          )}
        </div>
      </div>

      <SlidesLayoutGallery
        open={gallery !== null}
        mode={gallery ?? 'insert'}
        layouts={layouts}
        html={samples}
        current={currentSlide?.layout ?? null}
        onClose={() => setGallery(null)}
        onPick={(layout) => (gallery === 'change' ? applyChange(layout) : insertLayout(layout))}
        onPreview={previewChange}
      />

      <SlidesPictureDialog
        open={picture !== null}
        workspaceId={workspaceId}
        slug={slug}
        value={picture?.value ?? null}
        onClose={() => setPicture(null)}
        onChoose={choosePicture}
      />

      <SlidesStatusBar onRefresh={() => void refresh()} refreshing={refreshing} />
    </div>
  );
}
