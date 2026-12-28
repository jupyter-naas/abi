'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, UserError, type Text } from '@/i18n/message';
import { officeApiError, officeErrorText } from '@/components/office/office-page';
import { OfficeConflictNotice } from '@/components/office/office-conflict';
import { createOfficeRevision, OfficeConflictError, officeConflict } from '@/lib/office-revision';
import { officeExportError } from '@/components/office/office-export';
import { useNavText } from '@/components/shell/nav-registry';
import { Loader2 } from 'lucide-react';
import { MonacoEditor } from '@/components/monaco/monaco-editor';
import { Header } from '@/components/shell/header';
import {
  SheetsMenuBar,
  type SheetsEditorMode,
} from '@/components/sheets/sheets-menu-bar';
import { WorkbookGrid } from '@/components/sheets/workbook-grid';
import { downloadOfficeHtml as downloadSheetsHtml, resolveSheetsPreviewAssets } from '@/components/office/office-assets';
import { SHEETS_MANUAL_EDIT_IDLE_MS } from '@/components/sheets/sheets-preview-fit';
import {
  clampTabIndex,
  deleteWorkbookTab,
  duplicateWorkbookTab,
  insertWorkbookTab,
  parseWorkbookTabs,
  reorderWorkbookTabs,
  type TabMutationResult,
} from '@/components/sheets/sheets-outline';
import { downloadSheetsWorkbookXlsx } from '@/lib/export-sheets-workbook-xlsx';
import { SheetsStatusBar } from '@/components/office/office-status-bar';
import { OfficeReadPage } from '@/components/office/office-read';
import { Loading } from '@/components/ui/spinner';
import { isMobileViewport, useIsMobile } from '@/hooks/use-is-mobile';
import {
  openSheetsAgentPane,
  sheetsApiErrorMessage,
  startNewWorkbook,
} from '@/lib/create-sheets-project';
import { copyWorkbookToMyDrive } from '@/lib/sheets-my-drive';
import { useConfirm } from '@/components/ui/dialogs';
import { authFetch } from '@/stores/auth';
import {
  SHEETS_DECK_UPDATED_EVENT,
  useSheetsStore,
  type SheetsWorkbookUpdatedDetail,
} from '@/stores/sheets';
import { cn } from '@/lib/utils';

/** What a tab change did, for the status line (`sheets.page.mutation`). */
type MutationAction = 'moved' | 'inserted' | 'duplicated' | 'deleted';

function isGitWriteRaceDetail(detail: string): boolean {
  const lowered = detail.toLowerCase();
  return (
    lowered.includes('pushrejected') ||
    lowered.includes('cannot lock ref') ||
    lowered.includes('but expected') ||
    lowered.includes('git write raced') ||
    lowered.includes('workbook sync raced') ||
    lowered.includes('workbook branch sync raced')
  );
}

function friendlyRuntimeDetail(detail: string | null | undefined): Text | null {
  if (!detail) return null;
  const trimmed = detail.trim();
  if (!trimmed) return null;
  if (isGitWriteRaceDetail(trimmed)) {
    return msg('documents.office.page.branchRaced', { noun: 'workbook' });
  }
  if (trimmed.startsWith('{') || trimmed.includes('"validations"')) {
    return msg('documents.office.page.reconnecting');
  }
  if (trimmed.toLowerCase().includes('already exists')) {
    return msg('documents.office.page.reconnecting');
  }
  return trimmed;
}

async function ensureSheetsRuntime(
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
    const res = await authFetch(
      `/api/sheets/projects/${encodeURIComponent(slug)}/runtime?workspace_id=${encodeURIComponent(workspaceId)}`,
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

export default function SheetsEditorPage() {
  const { confirm, dialog: confirmDialog } = useConfirm();
  const t = useTranslations('documents.office.page');
  const tk = useTranslations('sheets.page');
  const tc = useTranslations('common');
  const text = useText();
  const nav = useNavText();
  const params = useParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const slug = typeof params?.slug === 'string' ? params.slug : '';
  const setSelectedSlug = useSheetsStore((s) => s.setSelectedSlug);
  const setSelectedTitle = useSheetsStore((s) => s.setSelectedTitle);
  const selectedIndex = useSheetsStore((s) => s.selectedIndex);
  const setSelectedIndex = useSheetsStore((s) => s.setSelectedIndex);
  const setTabCount = useSheetsStore((s) => s.setTabCount);
  const setFilmstrip = useSheetsStore((s) => s.setFilmstrip);
  const setReorderOpenWorkbook = useSheetsStore((s) => s.setReorderOpenWorkbook);
  const setEditorMode = useSheetsStore((s) => s.setEditorMode);
  const setRuntimeStatus = useSheetsStore((s) => s.setRuntimeStatus);
  const setRuntimeMeta = useSheetsStore((s) => s.setRuntimeMeta);
  const setWorkbookDirty = useSheetsStore((s) => s.setWorkbookDirty);
  const setWorkbookSource = useSheetsStore((s) => s.setWorkbookSource);
  const runtimeStatus = useSheetsStore((s) => s.runtimeStatus);
  const runtimeDetail = useSheetsStore((s) => s.runtimeDetail);
  const refreshToken = useSheetsStore((s) => s.refreshToken);
  const agentWriting = useSheetsStore((s) => s.agentWriting);
  // A phone reads the workbook; editing, and so the agent pane and the runtime, are a computer's (D1).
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
  const [conflict, setConflict] = useState(false);
  const [revision] = useState(() => createOfficeRevision(setConflict));
  const [mode, setMode] = useState<SheetsEditorMode>('preview');
  const [mutating, setMutating] = useState(false);
  const previewTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [previewHtml, setPreviewHtml] = useState('');
  const dirtyRef = useRef(false);
  const htmlRef = useRef('');
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const loadGenRef = useRef(0);
  const skipTokenEffectRef = useRef(true);
  const saveInFlight = useRef(false);
  const saveRef = useRef<() => Promise<void>>(async () => {});
  const refreshRef = useRef<() => Promise<void>>(async () => {});
  // A phone reads without the runtime; a window widened past a phone's width starts it then.
  const runtimeSkippedRef = useRef(false);

  useEffect(() => {
    if (!slug || isPhone) return;
    openSheetsAgentPane({ slug });
  }, [slug, isPhone]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [slug, setSelectedIndex]);

  useEffect(() => {
    dirtyRef.current = dirty;
    setWorkbookDirty(dirty);
  }, [dirty, setWorkbookDirty]);

  useEffect(() => {
    htmlRef.current = html;
  }, [html]);

  useEffect(() => {
    return () => {
      useSheetsStore.getState().setWorkbookDirty(false);
      useSheetsStore.getState().setWorkbookSource(null);
    };
  }, []);

  const applyRuntime = useCallback(
    (runtime: Awaited<ReturnType<typeof ensureSheetsRuntime>>) => {
      setRuntimeMeta({
        forgejoBranch: runtime.branch ?? (slug ? `sheets/${slug}` : null),
        coderWorkspace: runtime.coder_workspace ?? (slug ? `sheets-${slug}` : null),
        coderPhase: runtime.phase ?? null,
        coderUiUrl: runtime.coder_ui_url ?? null,
      });
      if (runtime.ensured && runtime.sidecar_ready) {
        setRuntimeStatus('ready', runtime.phase ? text(msg('documents.office.page.runtimePhase', { phase: runtime.phase })) : null);
      } else if (runtime.ensured) {
        setRuntimeStatus(
          'degraded',
          text(runtime.detail || msg('documents.office.page.sidecarNotReady')),
        );
      } else {
        setRuntimeStatus(
          'error',
          text(runtime.detail || msg('documents.office.page.coderFallback')),
        );
      }
    },
    [setRuntimeMeta, setRuntimeStatus, slug, text],
  );

  const loadWorkbook = useCallback(
    async (opts?: { quiet?: boolean; ensureRuntime?: boolean; keepEdits?: boolean }): Promise<boolean> => {
      if (!workspaceId || !slug) return false;
      const quiet = Boolean(opts?.quiet);
      const wantsRuntime = opts?.ensureRuntime !== false;
      const ensureRuntime = wantsRuntime && !isMobileViewport();
      if (wantsRuntime && !ensureRuntime) runtimeSkippedRef.current = true;
      const gen = ++loadGenRef.current;
      if (quiet) {
        setRefreshing(true);
      } else {
        setLoading(true);
        if (ensureRuntime) setRuntimeStatus('ensuring');
      }
      setError(null);
      try {
        const [projRes, workbookRes] = await Promise.all([
          authFetch(
            `/api/sheets/projects/${encodeURIComponent(slug)}?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
            { cache: 'no-store' },
          ),
          authFetch(
            `/api/sheets/projects/${encodeURIComponent(slug)}/workbook?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
            { cache: 'no-store' },
          ),
        ]);
        if (gen !== loadGenRef.current) return false;
        if (!projRes.ok || !workbookRes.ok) {
          const body = (await (projRes.ok ? workbookRes : projRes)
            .json()
            .catch(() => ({}))) as { detail?: unknown };
          throw officeApiError(sheetsApiErrorMessage(body.detail, ''), msg('documents.office.page.loadFailed', { noun: 'workbook' }));
        }
        const proj = (await projRes.json()) as {
          title: string;
          branch?: string;
        };
        const workbook = (await workbookRes.json()) as {
          html: string;
          commit_sha?: string;
          source?: string;
        };
        if (gen !== loadGenRef.current) return false;
        if (opts?.keepEdits && dirtyRef.current) {
          // Edits made while this load ran: they stay, on the revision they started from.
          setStatus(msg('documents.office.page.updatedOnServer', { noun: 'workbook' }));
          return false;
        }
        revision.load(workbook.commit_sha ?? '');
        setTitle(proj.title);
        setHtml(workbook.html);
        setPreviewHtml(workbook.html);
        setSelectedIndex(
          clampTabIndex(
            useSheetsStore.getState().selectedIndex,
            parseWorkbookTabs(workbook.html).length,
          ),
        );
        setDirty(false);
        setWorkbookSource(
          workbook.source === 'sidecar' || workbook.source === 'forgejo' ? workbook.source : null,
        );
        setSelectedSlug(slug);
        setSelectedTitle(proj.title);
        setRuntimeMeta({
          forgejoBranch: proj.branch || `sheets/${slug}`,
          coderWorkspace: `sheets-${slug}`,
        });
        if (quiet) {
          const src =
            workbook.source === 'sidecar'
              ? 'workspace'
              : workbook.source === 'forgejo'
                ? 'forgejo'
                : null;
          setStatus(msg('documents.office.page.refreshed', { noun: 'workbook', source: src ?? 'none' }));
        }
        setLoading(false);
        setRefreshing(false);
        if (ensureRuntime) {
          const runtime = await ensureSheetsRuntime(workspaceId, slug, quiet ? 2 : 6);
          if (gen === loadGenRef.current) applyRuntime(runtime);
        }
        return true;
      } catch (e) {
        if (gen !== loadGenRef.current) return false;
        const message = (e as Error).message;
        const shown = officeErrorText(e);
        // Workbook load Forgejo races are not a Coder outage; keep banners separate.
        setError(
          isGitWriteRaceDetail(message)
            ? msg('documents.office.page.syncRaced', { noun: 'workbook' })
            : shown,
        );
        if (!quiet && !isGitWriteRaceDetail(message)) {
          setRuntimeStatus('error', text(shown));
        } else if (!quiet) {
          const friendly = friendlyRuntimeDetail(message);
          setRuntimeStatus('degraded', friendly ? text(friendly) : null);
        }
        return false;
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
      setWorkbookSource,
      setSelectedIndex,
      applyRuntime,
      revision,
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
    await loadWorkbook({ quiet: true, ensureRuntime: true });
  }, [loadWorkbook, confirm, t, tc]);

  useEffect(() => {
    void loadWorkbook({ quiet: false, ensureRuntime: true });
  }, [loadWorkbook]);

  useEffect(() => {
    if (isPhone || !runtimeSkippedRef.current) return;
    runtimeSkippedRef.current = false;
    void loadWorkbook({ quiet: true, ensureRuntime: true });
  }, [isPhone, loadWorkbook]);

  // Auto-refresh when Abi (or store) bumps refreshToken after a sheets write tool.
  useEffect(() => {
    if (skipTokenEffectRef.current) {
      skipTokenEffectRef.current = false;
      return;
    }
    if (!refreshToken) return;
    if (dirtyRef.current) {
      setStatus(msg('documents.office.page.updatedOnServer', { noun: 'workbook' }));
      return;
    }
    void loadWorkbook({ quiet: true, ensureRuntime: false, keepEdits: true });
  }, [refreshToken, loadWorkbook]);

  useEffect(() => {
    const onUpdated = (event: Event) => {
      const detail = (event as CustomEvent<SheetsWorkbookUpdatedDetail>).detail;
      if (detail?.slug && detail.slug !== slug) return;
      useSheetsStore.getState().requestWorkbookRefresh(detail?.slug ?? slug);
    };
    window.addEventListener(SHEETS_DECK_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(SHEETS_DECK_UPDATED_EVENT, onUpdated);
  }, [slug]);

  useEffect(() => {
    setEditorMode(mode);
  }, [mode, setEditorMode]);

  useEffect(() => {
    if (previewTimer.current) clearTimeout(previewTimer.current);
    previewTimer.current = setTimeout(() => setPreviewHtml(html), 350);
    return () => {
      if (previewTimer.current) clearTimeout(previewTimer.current);
    };
  }, [html]);

  const save = useCallback(async () => {
    const workbook = htmlRef.current;
    if (!workspaceId || !slug || !workbook) return;
    if (saveInFlight.current || revision.inConflict()) return;
    saveInFlight.current = true;
    setSaving(true);
    setError(null);
    setStatus(null);
    const saved = revision.saving();
    try {
      const res = await authFetch(`/api/sheets/projects/${encodeURIComponent(slug)}/workbook`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          workspace_id: workspaceId,
          base: revision.base(),
          html: workbook,
          message: `chore(workbook): update ${slug}`,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        throw officeConflict(res.status, body.detail) ?? officeApiError(sheetsApiErrorMessage(body.detail, ''), msg('documents.office.page.saveFailed', { status: res.status }));
      }
      const body = (await res.json()) as { commit_sha?: string };
      saved(body.commit_sha);
      // A save response must not clear edits made while that save was in flight.
      if (htmlRef.current === workbook) {
        dirtyRef.current = false;
        setDirty(false);
      }
      setStatus(msg('documents.office.page.saved', { sha: body.commit_sha ? body.commit_sha.slice(0, 7) : 'none', newer: 'no' }));
    } catch (e) {
      if (!revision.refused(e)) setError(officeErrorText(e));
    } finally {
      saveInFlight.current = false;
      setSaving(false);
      if (htmlRef.current !== workbook) {
        if (saveTimer.current) clearTimeout(saveTimer.current);
        saveTimer.current = setTimeout(() => void saveRef.current(), SHEETS_MANUAL_EDIT_IDLE_MS);
      }
    }
  }, [workspaceId, slug, revision]);

  const saveToMyDrive = useCallback(async () => {
    if (!slug || !html) return;
    setSavingToDrive(true);
    setError(null);
    setStatus(null);
    try {
      const { relativePath } = await copyWorkbookToMyDrive({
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

  // ⌘/Ctrl+S Save, ⌘/Ctrl+R Refresh (intercept browser reload).
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      if (!mod) return;
      const key = event.key.toLowerCase();
      if (key === 's') {
        if (event.target instanceof HTMLInputElement) event.target.blur();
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

  const exportXlsx = async () => {
    if (!workspaceId || !slug) return;
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      if (dirtyRef.current) {
        await save();
        if (dirtyRef.current) throw new UserError(msg('sheets.page.saveBeforeExport'));
      }
      await downloadSheetsWorkbookXlsx(workspaceId, slug, `${slug}.xlsx`);
      setStatus(msg('sheets.page.downloadedXlsx'));
    } catch (e) {
      setError(officeExportError(e, 'XLSX'));
    } finally {
      setExporting(false);
    }
  };

  const tabs = useMemo(() => parseWorkbookTabs(html), [html]);
  const currentIndex = clampTabIndex(selectedIndex, tabs.length);

  useEffect(() => {
    setTabCount(tabs.length);
  }, [tabs.length, setTabCount]);

  const applyMutation = useCallback(
    async (run: (base: string) => Promise<TabMutationResult>, action: MutationAction) => {
      if (!workspaceId || !slug) return;
      if (dirtyRef.current) {
        await saveRef.current();
        if (dirtyRef.current) { setError(msg('sheets.page.saveBeforeChange')); return; }
      }
      setMutating(true);
      setError(null);
      setStatus(null);
      try {
        const result = await run(revision.base());
        if (result.commit_sha) revision.load(result.commit_sha);
        if (result.html) {
            setHtml(result.html);
          setPreviewHtml(result.html);
        }
        setSelectedIndex(result.section_index);
        setDirty(false);
        setStatus(msg('sheets.page.mutation', { action, index: result.section_index + 1, count: result.section_count }));
      } catch (e) {
        if (!(e instanceof OfficeConflictError)) {
          setError(officeErrorText(e));
        } else if (dirtyRef.current) {
          revision.refused(e);
        } else if (await loadWorkbook({ quiet: true, ensureRuntime: false, keepEdits: true })) {
          // Nothing unsaved to lose: the latest version, as Slides does.
          setStatus(msg('documents.office.conflict.reloaded', { noun: 'workbook' }));
        }
      } finally {
        setMutating(false);
      }
    },
    [workspaceId, slug, setSelectedIndex, revision, loadWorkbook],
  );

  useEffect(() => {
    if (!workspaceId || !slug) {
      setFilmstrip(null);
      return;
    }
    setFilmstrip({
      workspaceId,
      slug,
      html: html,
      disabled: mutating || loading || !html,
    });
  }, [workspaceId, slug, previewHtml, html, mutating, loading, setFilmstrip]);

  useEffect(() => {
    setReorderOpenWorkbook((fromIndex, toIndex) => {
      if (fromIndex === toIndex) return;
      void applyMutation(
        (base) => reorderWorkbookTabs(workspaceId, slug, base, fromIndex, toIndex),
        'moved',
      );
    });
  }, [workspaceId, slug, applyMutation, setReorderOpenWorkbook]);

  useEffect(() => {
    return () => {
      setFilmstrip(null);
      setReorderOpenWorkbook(null);
      setTabCount(0);
    };
  }, [setFilmstrip, setReorderOpenWorkbook, setTabCount]);

  const exportHtml = async () => {
    const live = htmlRef.current || html;
    if (!live) {
      setError(msg('documents.office.page.emptyExport', { noun: 'workbook' }));
      return;
    }
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      const inlined = await resolveSheetsPreviewAssets(live, workspaceId, slug);
      downloadSheetsHtml(`${slug || 'workbook'}.html`, inlined);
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
    }, SHEETS_MANUAL_EDIT_IDLE_MS);
  }, []);

  useEffect(() => {
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    };
  }, []);

  const tabActionsDisabled = mutating || loading || !html;

  const insertSelectedTab = () => {
    const after = tabs.length ? currentIndex : -1;
    void applyMutation(
      (base) => insertWorkbookTab(workspaceId, slug, base, after),
      'inserted',
    );
  };

  const duplicateSelectedTab = () => {
    void applyMutation(
      (base) => duplicateWorkbookTab(workspaceId, slug, base, currentIndex),
      'duplicated',
    );
  };

  const deleteSelectedTab = async () => {
    if (tabs.length <= 1) return;
    if (!(await confirm({ title: tk('deleteConfirm') }))) return;
    void applyMutation(
      (base) => deleteWorkbookTab(workspaceId, slug, base, currentIndex),
      'deleted',
    );
  };

  const menuBar = (
    <SheetsMenuBar
      onNewWorkbook={() => {
        if (!workspaceId) return;
        void startNewWorkbook(workspaceId, (href) => router.push(href)).catch((e) => {
          setError(sheetsApiErrorMessage((e as Error).message, '') || msg('sheets.page.createFailed'));
        });
      }}
      onCommit={() => void save()}
      commitDisabled={saving || !dirty || loading || conflict}
      onSaveToMyDrive={() => void saveToMyDrive()}
      saveToMyDriveDisabled={savingToDrive || loading || !html}
      onExportXlsx={() => void exportXlsx()}
      onExportHtml={() => void exportHtml()}
      exportDisabled={exporting || loading}
      onInsertTab={insertSelectedTab}
      insertTabDisabled={tabActionsDisabled}
      onDuplicateTab={duplicateSelectedTab}
      duplicateTabDisabled={tabActionsDisabled || !tabs.length}
      onDeleteTab={deleteSelectedTab}
      deleteTabDisabled={tabActionsDisabled || tabs.length <= 1}
      mode={mode}
      onModeChange={(next) => {
        setMode(next);
      }}
      onRefresh={() => void refresh()}
      refreshDisabled={loading || refreshing}
      trailing={
        status || dirty || saving || savingToDrive || refreshing ? (
          <div className="ms-2 flex items-center gap-2 border-s border-border ps-2">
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

  if (isPhone) {
    return (
      <OfficeReadPage title={title} loading={loading} loader={<Loading label={tk('loading')} className="flex-1" />} error={error}>
        <WorkbookGrid
          key={slug}
          readOnly
          html={html}
          workspaceId={workspaceId}
          selectedIndex={currentIndex}
          onSelect={setSelectedIndex}
          onChange={() => undefined}
        />
      </OfficeReadPage>
    );
  }

  if (loading) {
    return (
      <div className="flex h-full flex-col">
        <Header
          title={title || nav.label('sheets')}
          subtitle={slug ? `sheets/${slug}/workbook.html` : undefined}
          nav={menuBar}
        />
        {confirmDialog}
        <div className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
          <Loader2 size={16} className="animate-spin" />
          {tk('loading')}
        </div>
        <SheetsStatusBar />
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <Header
        title={title}
        subtitle={tk('subtitle', { count: tabs.length })}
        nav={menuBar}
      />
      {confirmDialog}

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      {conflict && (
        <OfficeConflictNotice
          noun="workbook"
          busy={saving || refreshing}
          onLoadLatest={() => void loadWorkbook({ quiet: true, ensureRuntime: false })}
          onKeepMine={() => {
            revision.keepMine();
            void save();
          }}
        />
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
              : t('coderUnavailable', { detail: runtimeDetail || t('coderUnavailableDefault') })
            : t('degraded', { noun: 'workbook', detail: runtimeDetail || t('sidecarNotReadyDefault') })}
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="relative min-h-0 flex-1">
        {/* Keep selection and undo history when switching between grid and code. */}
        <div
          className={cn(
            'absolute inset-0',
            mode !== 'preview' && 'invisible pointer-events-none',
          )}
          aria-hidden={mode !== 'preview'}
        >
          <WorkbookGrid
            key={slug}
            html={html}
            workspaceId={workspaceId}
            selectedIndex={currentIndex}
            onSelect={setSelectedIndex}
            disabled={mutating || agentWriting}
            onChange={(next) => {
              htmlRef.current = next;
              dirtyRef.current = true;
              setHtml(next);
              setDirty(true);
              scheduleManualSave();
            }}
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
                        setHtml(value ?? '');
                setDirty(true);
              }}
              onMount={(editor, monaco) => {
                // Override Monaco save / browser-reload chords for Sheets.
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

      <SheetsStatusBar onRefresh={() => void refresh()} refreshing={refreshing} />
    </div>
  );
}
