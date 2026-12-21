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
import {
  SlidesPreviewFrame,
  type SlidesPreviewFrameHandle,
} from '@/components/slides/slides-preview-frame';
import { downloadOfficeHtml as downloadSlidesHtml, resolveSlidesPreviewAssets } from '@/components/office/office-assets';
import {
  applySlidesTextEdits,
  collectSlidesTextEdits,
  sanitizeSlidesEditHtml,
  SLIDES_MANUAL_EDIT_IDLE_MS,
  type SlidesTextEdit,
} from '@/components/slides/slides-preview-fit';
import {
  clampSlideIndex,
  deleteSlide,
  duplicateSlide,
  insertSlide,
  parseSlidesOutline,
  reorderSlides,
  type SlideLayout,
  type SlideMutationResult,
} from '@/components/slides/slides-outline';
import { SlidesStatusBar } from '@/components/office/office-status-bar';
import { OfficeReadFooter, OfficeReadPage } from '@/components/office/office-read';
import { isMobileViewport, useIsMobile } from '@/hooks/use-is-mobile';
import { OfficeCreateLoader } from '@/components/office/office-create-loader';
import {
  clearOfficeCreate,
  pushOfficeCreate,
  useOfficeCreateStore,
} from '@/components/office/office-create-state';
import { openSlidesAgentPane, slidesApiErrorMessage } from '@/lib/create-slides-project';
import { copyDeckToMyDrive } from '@/lib/slides-my-drive';
import { createOfficeSaveQueue, type OfficeSaveQueue } from '@/lib/office-save-queue';
import { useConfirm } from '@/components/ui/dialogs';
import { authFetch } from '@/stores/auth';
import {
  SLIDES_DECK_UPDATED_EVENT,
  useSlidesStore,
  type SlidesDeckUpdatedDetail,
} from '@/stores/slides';
import { cn } from '@/lib/utils';

/** What a slide change did, for the status line (`slides.page.mutation`). */
type MutationAction = 'moved' | 'inserted' | 'duplicated' | 'deleted';

function isGitWriteRaceDetail(detail: string): boolean {
  const lowered = detail.toLowerCase();
  return (
    lowered.includes('pushrejected') ||
    lowered.includes('cannot lock ref') ||
    lowered.includes('but expected') ||
    lowered.includes('git write raced') ||
    lowered.includes('deck sync raced') ||
    lowered.includes('deck branch sync raced')
  );
}

function friendlyRuntimeDetail(detail: string | null | undefined): Text | null {
  if (!detail) return null;
  const trimmed = detail.trim();
  if (!trimmed) return null;
  if (isGitWriteRaceDetail(trimmed)) {
    return msg('documents.office.page.branchRaced', { noun: 'deck' });
  }
  if (trimmed.startsWith('{') || trimmed.includes('"validations"')) {
    return msg('documents.office.page.reconnecting');
  }
  if (trimmed.toLowerCase().includes('already exists')) {
    return msg('documents.office.page.reconnecting');
  }
  return trimmed;
}

async function ensureSlidesRuntime(
  workspaceId: string,
  slug: string,
  attempts = 6,
): Promise<{
  ensured: boolean;
  sidecar_ready?: boolean;
  detail?: Text | null;
  phase?: string | null;
  coder_workspace?: string | null;
  branch?: string | null;
  coder_ui_url?: string | null;
  environment_id?: string | null;
}> {
  let lastDetail: Text | null = null;
  let lastEnsured: {
    ensured: boolean;
    sidecar_ready?: boolean;
    detail?: Text | null;
    phase?: string | null;
    coder_workspace?: string | null;
    branch?: string | null;
    coder_ui_url?: string | null;
    environment_id?: string | null;
  } | null = null;
  let lastMeta: {
    coder_workspace?: string | null;
    branch?: string | null;
    coder_ui_url?: string | null;
    environment_id?: string | null;
  } = {};
  for (let i = 0; i < attempts; i++) {
    try {
      const res = await authFetch(
        `/api/slides/projects/${encodeURIComponent(slug)}/runtime?workspace_id=${encodeURIComponent(workspaceId)}`,
        { method: 'POST' },
      );
      const body = (await res.json().catch(() => ({}))) as {
        ensured?: boolean;
        sidecar_ready?: boolean;
        detail?: string;
        phase?: string;
        coder_workspace?: string;
        branch?: string;
        coder_ui_url?: string;
        environment_id?: string;
      };
      lastMeta = {
        coder_workspace: body.coder_workspace ?? lastMeta.coder_workspace,
        branch: body.branch ?? lastMeta.branch,
        coder_ui_url: body.coder_ui_url ?? lastMeta.coder_ui_url,
        environment_id: body.environment_id ?? lastMeta.environment_id,
      };
      if (res.ok && body.ensured) {
        const result = {
          ensured: true,
          sidecar_ready: Boolean(body.sidecar_ready),
          detail: friendlyRuntimeDetail(body.detail) ?? null,
          phase: body.phase ?? null,
          coder_workspace: body.coder_workspace ?? lastMeta.coder_workspace,
          branch: body.branch ?? lastMeta.branch,
          coder_ui_url: body.coder_ui_url ?? lastMeta.coder_ui_url,
          environment_id: body.environment_id ?? lastMeta.environment_id,
        };
        // Settle only when sidecar is healthy. Returning on the first
        // ensured=true stuck the degraded banner while :8378 was still starting.
        if (result.sidecar_ready) {
          return result;
        }
        lastEnsured = result;
        if (i < attempts - 1) {
          await new Promise((r) => setTimeout(r, 1500 * Math.min(i + 1, 4)));
          continue;
        }
        return result;
      }
      lastDetail =
        friendlyRuntimeDetail(body.detail) || msg('documents.office.page.ensureFailed', { status: res.status });
    } catch (err) {
      // Network / connection-reset during optional Coder ensure must not trip
      // the workspace Async Error overlay; Preview already loaded from Forgejo.
      lastDetail = friendlyRuntimeDetail((err as Error)?.message) || msg('documents.office.page.ensureUnavailable');
    }
    if (i < attempts - 1) {
      await new Promise((r) => setTimeout(r, 1200 * (i + 1)));
    }
  }
  if (lastEnsured) {
    return lastEnsured;
  }
  return {
    ensured: false,
    detail: lastDetail,
    coder_workspace: lastMeta.coder_workspace ?? null,
    branch: lastMeta.branch ?? null,
    coder_ui_url: lastMeta.coder_ui_url ?? null,
    environment_id: lastMeta.environment_id ?? null,
  };
}

export default function SlidesEditorPage() {
  const { confirm, dialog: confirmDialog } = useConfirm();
  const t = useTranslations('documents.office.page');
  const tk = useTranslations('slides.page');
  const tc = useTranslations('common');
  const text = useText();
  const nav = useNavText();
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
  const setRuntimeStatus = useSlidesStore((s) => s.setRuntimeStatus);
  const setRuntimeMeta = useSlidesStore((s) => s.setRuntimeMeta);
  const setDeckDirty = useSlidesStore((s) => s.setDeckDirty);
  const setDeckSource = useSlidesStore((s) => s.setDeckSource);
  const runtimeStatus = useSlidesStore((s) => s.runtimeStatus);
  const runtimeDetail = useSlidesStore((s) => s.runtimeDetail);
  const refreshToken = useSlidesStore((s) => s.refreshToken);
  const agentWriting = useSlidesStore((s) => s.agentWriting);
  // A phone reads the deck; editing, and so the agent pane and the runtime, are a computer's (D1).
  const isPhone = useIsMobile();

  const [title, setTitle] = useState(slug);
  const [html, setHtml] = useState('');
  const [dirty, setDirty] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savingToDrive, setSavingToDrive] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const [status, setStatus] = useState<Text | null>(null);
  const [mode, setMode] = useState<SlidesEditorMode>('preview');
  const [manualEdit, setManualEdit] = useState(false);
  const [holdPreview, setHoldPreview] = useState(false);
  const [mutating, setMutating] = useState(false);
  const creating = useOfficeCreateStore((s) => s.kind === 'deck');
  const previewRef = useRef<SlidesPreviewFrameHandle>(null);
  const previewTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [previewHtml, setPreviewHtml] = useState('');
  const dirtyRef = useRef(false);
  const htmlRef = useRef('');
  const manualEditRef = useRef(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const loadGenRef = useRef(0);
  const skipTokenEffectRef = useRef(true);
  const saveRef = useRef<() => Promise<void>>(async () => {});
  const saveQueueRef = useRef<OfficeSaveQueue<{ commit_sha?: string }> | null>(null);
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  // A phone reads without the runtime; a window widened past a phone's width starts it then.
  const runtimeSkippedRef = useRef(false);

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
    htmlRef.current = html;
  }, [html]);

  useEffect(() => {
    manualEditRef.current = manualEdit;
  }, [manualEdit]);

  useEffect(() => {
    return () => {
      useSlidesStore.getState().setDeckDirty(false);
      useSlidesStore.getState().setDeckSource(null);
    };
  }, []);

  const applyRuntime = useCallback(
    (runtime: Awaited<ReturnType<typeof ensureSlidesRuntime>>) => {
      setRuntimeMeta({
        forgejoBranch: runtime.branch ?? (slug ? `slides/${slug}` : null),
        coderWorkspace: runtime.coder_workspace ?? (slug ? `slides-${slug}` : null),
        coderPhase: runtime.phase ?? null,
        coderUiUrl: runtime.coder_ui_url ?? null,
      });
      if (runtime.ensured && runtime.sidecar_ready) {
        setRuntimeStatus('ready', runtime.phase ? text(msg('documents.office.page.runtimePhase', { phase: runtime.phase })) : null);
      } else if (runtime.ensured) {
        // Sidecar still warming; Forgejo HTML already drives Preview.
        setRuntimeStatus(
          'degraded',
          text(runtime.detail || msg('slides.page.sidecarWarming')),
        );
      } else {
        // Local / no coding sidecar: Preview is Forgejo HTML. Do not surface a
        // "Coder runtime unavailable" banner — Coder is deploy-only.
        setRuntimeStatus('idle', null);
      }
    },
    [setRuntimeMeta, setRuntimeStatus, slug, text],
  );

  const loadDeck = useCallback(
    async (opts?: { quiet?: boolean; ensureRuntime?: boolean }) => {
      if (!workspaceId || !slug) return;
      const quiet = Boolean(opts?.quiet);
      const wantsRuntime = opts?.ensureRuntime !== false;
      const ensureRuntime = wantsRuntime && !isMobileViewport();
      if (wantsRuntime && !ensureRuntime) runtimeSkippedRef.current = true;
      const gen = ++loadGenRef.current;
      if (quiet) {
        setRefreshing(true);
      } else {
        setLoading(true);
        setRuntimeStatus('idle', null);
      }
      setError(null);
      try {
        const [projRes, deckRes] = await Promise.all([
          authFetch(
            `/api/slides/projects/${encodeURIComponent(slug)}?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
            { cache: 'no-store' },
          ),
          authFetch(
            `/api/slides/projects/${encodeURIComponent(slug)}/deck?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
            { cache: 'no-store' },
          ),
        ]);
        if (gen !== loadGenRef.current) return;
        if (!projRes.ok || !deckRes.ok) {
          const body = (await (projRes.ok ? deckRes : projRes)
            .json()
            .catch(() => ({}))) as { detail?: unknown };
          throw officeApiError(slidesApiErrorMessage(body.detail, ''), msg('documents.office.page.loadFailed', { noun: 'deck' }));
        }
        const proj = (await projRes.json()) as {
          title: string;
          branch?: string;
        };
        const deck = (await deckRes.json()) as { html: string; source?: string };
        if (gen !== loadGenRef.current) return;
        setTitle(proj.title);
        setHoldPreview(false);
        setHtml(deck.html);
        setPreviewHtml(deck.html);
        setSelectedIndex(
          clampSlideIndex(
            useSlidesStore.getState().selectedIndex,
            parseSlidesOutline(deck.html).length,
          ),
        );
        saveQueueRef.current?.load(deck.html);
        setDirty(false);
        setDeckSource(
          deck.source === 'sidecar' || deck.source === 'forgejo' ? deck.source : null,
        );
        setSelectedSlug(slug);
        setSelectedTitle(proj.title);
        setRuntimeMeta({
          forgejoBranch: proj.branch || `slides/${slug}`,
          coderWorkspace: `slides-${slug}`,
        });
        if (quiet) {
          const src =
            deck.source === 'sidecar'
              ? 'workspace'
              : deck.source === 'forgejo'
                ? 'forgejo'
                : null;
          setStatus(msg('documents.office.page.refreshed', { noun: 'deck', source: src ?? 'none' }));
        }
        setLoading(false);
        setRefreshing(false);
        // A quiet refresh of the page File → New left must not end that create.
        if (!quiet) clearOfficeCreate();
        if (ensureRuntime) {
          // Fire-and-forget: Preview already has Forgejo HTML. Coder ensure is
          // optional (deployed sidecar) and must not block or alarm locally.
          // Overlay and editor wait only on HTML.
          void ensureSlidesRuntime(workspaceId, slug, quiet ? 2 : 6)
            .then((runtime) => {
              if (gen !== loadGenRef.current) return;
              applyRuntime(runtime);
            })
            .catch(() => {
              if (gen !== loadGenRef.current) return;
              applyRuntime({ ensured: false, detail: null });
            });
        } else {
          setRuntimeStatus('idle', null);
        }
      } catch (e) {
        if (gen !== loadGenRef.current) return;
        // A quiet refresh of the page File → New left must not end that create.
        if (!quiet) clearOfficeCreate();
        const message = (e as Error).message;
        const shown = officeErrorText(e);
        // Deck load Forgejo races are not a Coder outage; keep banners separate.
        setError(
          isGitWriteRaceDetail(message)
            ? msg('documents.office.page.syncRaced', { noun: 'deck' })
            : shown,
        );
        if (!quiet && !isGitWriteRaceDetail(message)) {
          // Missing slug / auth / forgejo — show as page error, not Coder.
          setRuntimeStatus('idle', null);
        } else if (!quiet) {
          const friendly = friendlyRuntimeDetail(message);
          setRuntimeStatus('degraded', friendly ? text(friendly) : null);
        }
      } finally {
        if (gen === loadGenRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [
      workspaceId,
      slug,
      setSelectedSlug,
      setSelectedTitle,
      setRuntimeStatus,
      setRuntimeMeta,
      setDeckSource,
      setSelectedIndex,
      applyRuntime,
      text,
    ],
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
    await loadDeck({ quiet: true, ensureRuntime: true });
  }, [loadDeck, confirm, t, tc]);

  useEffect(() => {
    void loadDeck({ quiet: false, ensureRuntime: true });
  }, [loadDeck]);

  useEffect(() => {
    if (isPhone || !runtimeSkippedRef.current) return;
    runtimeSkippedRef.current = false;
    void loadDeck({ quiet: true, ensureRuntime: true });
  }, [isPhone, loadDeck]);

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
    void loadDeck({ quiet: true, ensureRuntime: false });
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

  useEffect(() => {
    if (holdPreview) return;
    if (previewTimer.current) clearTimeout(previewTimer.current);
    previewTimer.current = setTimeout(() => setPreviewHtml(html), 350);
    return () => {
      if (previewTimer.current) clearTimeout(previewTimer.current);
    };
  }, [html, holdPreview]);

  // One save queue per deck: switching decks or unmounting makes in-flight saves stale.
  useEffect(() => {
    if (!workspaceId || !slug) return;
    const queue = createOfficeSaveQueue(async (html: string) => {
      const res = await authFetch(`/api/slides/projects/${encodeURIComponent(slug)}/deck`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          workspace_id: workspaceId,
          html,
          message: `chore(deck): update ${slug}`,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        throw officeApiError(slidesApiErrorMessage(body.detail, ''), msg('documents.office.page.saveFailed', { status: res.status }));
      }
      return (await res.json()) as { commit_sha?: string };
    });
    saveQueueRef.current = queue;
    setSaving(false);
    return () => {
      queue.dispose();
      if (saveQueueRef.current === queue) saveQueueRef.current = null;
    };
  }, [workspaceId, slug]);

  const save = useCallback(async () => {
    const queue = saveQueueRef.current;
    if (!queue) return;
    setSaving(true);
    setError(null);
    setStatus(null);
    const outcome = await queue.save();
    if (outcome.status === 'stale' || queue !== saveQueueRef.current) return;
    setSaving(queue.isSaving());
    setDirty(queue.isDirty());
    if (outcome.status === 'saved') {
      const sha = outcome.result.commit_sha;
      setStatus(
        msg('documents.office.page.saved', {
          sha: sha ? sha.slice(0, 7) : 'none',
          newer: outcome.dirty ? 'yes' : 'no',
        }),
      );
    } else if (outcome.status === 'failed') {
      setError(officeErrorText(outcome.error));
    }
  }, []);

  const saveToMyDrive = useCallback(async () => {
    if (!slug || !html) return;
    setSavingToDrive(true);
    setError(null);
    setStatus(null);
    try {
      const { relativePath } = await copyDeckToMyDrive({
        slug,
        html,
        title,
        workspaceId,
      });
      setStatus(msg('documents.office.page.copiedToMyFiles', { path: relativePath }));
    } catch (e) {
      setError(officeErrorText(e));
    } finally {
      setSavingToDrive(false);
    }
  }, [slug, html, title, workspaceId]);

  useEffect(() => {
    saveRef.current = save;
  }, [save]);
  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);

  const deleteSelectedSlideRef = useRef<() => void>(() => {});

  // ⌘/Ctrl+S Save, ⌘/Ctrl+R Refresh (intercept browser reload). Delete slide when not typing.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      if (!mod) {
        if (
          event.key === 'Delete' &&
          !manualEditRef.current &&
          !isSlidesTypingTarget(event.target)
        ) {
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
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, []);

  const exportPptx = async () => {
    // Preview iframe stays mounted (hidden in Code mode) so export stays available.
    // Export goes through postMessage; sandbox omits allow-same-origin.
    if (!previewRef.current) {
      setError(msg('documents.office.export.notReady', { format: 'PPTX' }));
      return;
    }
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      await previewRef.current.exportPptx();
      setStatus(msg('documents.office.page.startedFromLive', { format: 'PPTX' }));
    } catch (e) {
      setError(officeExportError(e, 'PPTX'));
    } finally {
      setExporting(false);
    }
  };

  const exportPdf = async () => {
    if (!previewRef.current) {
      setError(msg('documents.office.export.notReady', { format: 'PDF' }));
      return;
    }
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      await previewRef.current.exportPdf();
    } catch (e) {
      setError(officeExportError(e, 'PDF'));
    } finally {
      setExporting(false);
    }
  };

  const slides = useMemo(() => parseSlidesOutline(html), [html]);
  const currentIndex = clampSlideIndex(selectedIndex, slides.length);

  // Publish the slide count so the chat pane can tell Abi "slide N of M".
  useEffect(() => {
    setSlideCount(slides.length);
  }, [slides.length, setSlideCount]);

  const applyMutation = useCallback(
    async (run: () => Promise<SlideMutationResult>, action: MutationAction) => {
      if (!workspaceId || !slug) return;
      if (dirtyRef.current) {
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
        if (result.html) {
          setHoldPreview(false);
          setHtml(result.html);
          setPreviewHtml(result.html);
        }
        setSelectedIndex(result.section_index);
        saveQueueRef.current?.load(result.html || htmlRef.current);
        setDirty(false);
        setStatus(msg('slides.page.mutation', { action, index: result.section_index + 1, count: result.section_count }));
      } catch (e) {
        setError(officeErrorText(e));
      } finally {
        setMutating(false);
      }
    },
    [workspaceId, slug, setSelectedIndex, confirm, t, tc],
  );

  useEffect(() => {
    if (!workspaceId || !slug) {
      setFilmstrip(null);
      return;
    }
    setFilmstrip({
      workspaceId,
      slug,
      html: holdPreview ? html : previewHtml || html,
      disabled: mutating || loading || !html,
    });
  }, [workspaceId, slug, previewHtml, html, holdPreview, mutating, loading, setFilmstrip]);

  useEffect(() => {
    setReorderOpenDeck((fromIndex, toIndex) => {
      if (fromIndex === toIndex) return;
      void applyMutation(
        () => reorderSlides(workspaceId, slug, fromIndex, toIndex),
        'moved',
      );
    });
  }, [workspaceId, slug, applyMutation, setReorderOpenDeck]);

  useEffect(() => {
    return () => {
      setFilmstrip(null);
      setReorderOpenDeck(null);
      setSlideCount(0);
    };
  }, [setFilmstrip, setReorderOpenDeck, setSlideCount]);

  const exportHtml = async () => {
    const live = previewHtml || html;
    if (!live) {
      setError(msg('documents.office.page.emptyExport', { noun: 'deck' }));
      return;
    }
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      const inlined = await resolveSlidesPreviewAssets(live, workspaceId, slug);
      downloadSlidesHtml(`${slug || 'deck'}.html`, inlined);
      setStatus(msg('documents.office.page.downloadedHtml'));
    } catch (e) {
      setError(officeExportError(e, 'HTML'));
    } finally {
      setExporting(false);
    }
  };

  const scheduleManualSave = useCallback(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      saveTimer.current = null;
      void saveRef.current();
    }, SLIDES_MANUAL_EDIT_IDLE_MS);
  }, []);

  useEffect(() => {
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    };
  }, []);

  const onManualEditCommit = useCallback(
    (edits: SlidesTextEdit[]) => {
      if (!Array.isArray(edits) || !edits.length) return;
      const baseline = new Map(
        collectSlidesTextEdits(htmlRef.current).map((edit) => [edit.path, edit.html]),
      );
      const changed = edits.filter((edit) => {
        const before = baseline.get(edit.path);
        if (before === undefined) return false;
        return sanitizeSlidesEditHtml(edit.html) !== sanitizeSlidesEditHtml(before);
      });
      if (!changed.length) return;
      const next = applySlidesTextEdits(htmlRef.current, changed);
      if (next === htmlRef.current) return;
      setHoldPreview(true);
      setHtml(next);
      saveQueueRef.current?.edit(next);
      setDirty(true);
      scheduleManualSave();
    },
    [scheduleManualSave],
  );

  const slideActionsDisabled = mutating || loading || !html;

  const insertSelectedSlide = (layout: SlideLayout) => {
    const after = slides.length ? currentIndex : -1;
    void applyMutation(
      () => insertSlide(workspaceId, slug, after, layout),
      'inserted',
    );
  };

  const duplicateSelectedSlide = () => {
    void applyMutation(
      () => duplicateSlide(workspaceId, slug, currentIndex),
      'duplicated',
    );
  };

  const deleteSelectedSlide = async () => {
    if (slides.length <= 1) return;
    if (!(await confirm({ title: tk('deleteConfirm') }))) return;
    void applyMutation(
      () => deleteSlide(workspaceId, slug, currentIndex),
      'deleted',
    );
  };
  deleteSelectedSlideRef.current = deleteSelectedSlide;

  const menuBar = (
    <SlidesMenuBar
      onNewPresentation={() => {
        pushOfficeCreate(router, 'deck', workspaceId);
      }}
      newDisabled={creating}
      onCommit={() => void save()}
      commitDisabled={saving || !dirty || loading}
      onSaveToMyDrive={() => void saveToMyDrive()}
      saveToMyDriveDisabled={savingToDrive || loading || !html}
      onExportPdf={() => void exportPdf()}
      onExportPptx={() => void exportPptx()}
      onExportHtml={() => void exportHtml()}
      exportDisabled={exporting || loading}
      onInsertSlide={insertSelectedSlide}
      insertSlideDisabled={slideActionsDisabled}
      onDuplicateSlide={duplicateSelectedSlide}
      duplicateSlideDisabled={slideActionsDisabled || !slides.length}
      onDeleteSlide={deleteSelectedSlide}
      deleteSlideDisabled={slideActionsDisabled || slides.length <= 1}
      mode={mode}
      onModeChange={(next) => {
        setMode(next);
        if (next !== 'preview') setManualEdit(false);
      }}
      manualEdit={manualEdit}
      onManualEditChange={setManualEdit}
      manualEditDisabled={slideActionsDisabled}
      onRefresh={() => void refresh()}
      refreshDisabled={loading || refreshing}
      trailing={
        status || dirty || saving || savingToDrive || refreshing ? (
          <div className="ml-2 flex items-center gap-2 border-l border-border pl-2">
            {status && (
              <span className="max-w-[28rem] truncate text-xs text-muted-foreground" title={text(status)}>
                {text(status)}
              </span>
            )}
            {dirty && <span className="text-xs text-amber-600">{t('unsaved')}</span>}
            {(saving || savingToDrive || refreshing) && (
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
          html={previewHtml}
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
        <Header
          title={title || nav.label('slides')}
          subtitle={slug ? `slides/${slug}/deck.html` : undefined}
          nav={menuBar}
        />
        {confirmDialog}
        <OfficeCreateLoader kind="deck" phase="opening" />
        <SlidesStatusBar />
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <Header
        title={title}
        subtitle={tk('subtitle')}
        nav={menuBar}
      />
      {confirmDialog}

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      {agentWriting && (
        <div className="border-b border-workspace-accent/20 bg-workspace-accent-10 px-4 py-2 text-xs text-foreground">
          {tk('agentWriting')}
        </div>
      )}

      {runtimeStatus === 'ensuring' && (
        <div className="border-b border-border/60 bg-muted/40 px-4 py-2 text-xs text-muted-foreground">
          {t('reconnecting')}
        </div>
      )}

      {(runtimeStatus === 'error' || runtimeStatus === 'degraded') && (
        <div
          className={cn(
            'border-b px-4 py-2 text-xs',
            runtimeStatus === 'error'
              ? 'border-amber-500/20 bg-amber-500/10 text-amber-800 dark:text-amber-200'
              : 'border-border/60 bg-muted/40 text-muted-foreground',
          )}
        >
          {runtimeStatus === 'error'
            ? runtimeDetail && isGitWriteRaceDetail(runtimeDetail)
              ? runtimeDetail
              : tk('liveEditUnavailable', { detail: runtimeDetail || tk('liveEditUnavailableDefault') })
            : tk('liveEditDegraded', { detail: runtimeDetail || tk('liveEditDegradedDefault') })}
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="relative min-h-0 flex-1">
        {/* Keep iframe mounted so PPTX export and live preview stay warm. */}
        <div
          className={cn(
            'absolute inset-0',
            mode !== 'preview' && 'invisible pointer-events-none',
          )}
          aria-hidden={mode !== 'preview'}
        >
          <SlidesPreviewFrame
            ref={previewRef}
            html={previewHtml}
            workspaceId={workspaceId}
            slug={slug}
            selectedIndex={currentIndex}
            onSelectedIndexChange={setSelectedIndex}
            manualEdit={manualEdit}
            onManualEditCommit={onManualEditCommit}
          />
        </div>

        {mode === 'code' && (
          <div className="absolute inset-0 min-h-0">
            <MonacoEditor
              height="100%"
              language="html"
              theme="vs-dark"
              value={html}
              onChange={(value) => {
                setHoldPreview(false);
                setHtml(value ?? '');
                saveQueueRef.current?.edit(value ?? '');
                setDirty(true);
              }}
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
              }}
            />
          </div>
        )}
        </div>
      </div>

      <SlidesStatusBar onRefresh={() => void refresh()} refreshing={refreshing} />
    </div>
  );
}
