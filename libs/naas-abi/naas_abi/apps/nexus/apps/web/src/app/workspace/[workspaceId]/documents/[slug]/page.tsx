'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { officeApiError, officeErrorText } from '@/components/office/office-page';
import { OfficeConflictNotice } from '@/components/office/office-conflict';
import { createOfficeRevision, OfficeConflictError, officeConflict } from '@/lib/office-revision';
import { officeExportError } from '@/components/office/office-export';
import { useNavText } from '@/components/shell/nav-registry';
import { Loader2 } from 'lucide-react';
import { MonacoEditor } from '@/components/monaco/monaco-editor';
import { Header } from '@/components/shell/header';
import {
  isDocumentsTypingTarget,
  DocumentsMenuBar,
  type DocumentsEditorMode,
} from '@/components/documents/documents-menu-bar';
import {
  DocumentsPreviewFrame,
  type DocumentsPreviewFrameHandle,
} from '@/components/documents/documents-preview-frame';
import { downloadOfficeHtml as downloadDocumentsHtml, resolveDocumentsPreviewAssets } from '@/components/office/office-assets';
import {
  applyDocumentsTextEdits,
  prepareSectionsPreviewHtml,
  collectDocumentsTextEdits,
  sanitizeDocumentsEditHtml,
  DOCUMENTS_MANUAL_EDIT_IDLE_MS,
  type DocumentsTextEdit,
} from '@/components/documents/documents-preview-fit';
import {
  clampSectionIndex,
  deleteSection,
  duplicateSection,
  applyDocumentCommands,
  paragraphStyleFromHeadingTag,
  parseDocumentsHeadingOutline,
  parseDocumentsOutline,
  parseDocumentsSectionOutline,
  reorderSections,
  type DocumentParagraphStyleId,
  type DocumentsInsertKind,
  type SectionMutationResult,
} from '@/components/documents/documents-outline';
import { DocumentsStatusBar } from '@/components/office/office-status-bar';
import { OfficeReadFooter, OfficeReadPage } from '@/components/office/office-read';
import { useIsMobile } from '@/hooks/use-is-mobile';
import {
  openDocumentsAgentPane,
  documentsApiErrorMessage,
} from '@/lib/create-documents-project';
import { OfficeCreateLoader } from '@/components/office/office-create-loader';
import {
  clearOfficeCreate,
  pushOfficeCreate,
  useOfficeCreateStore,
} from '@/components/office/office-create-state';
import { copyDocumentToMyDrive } from '@/lib/documents-my-drive';
import { createOfficeSaveQueue, type OfficeSaveQueue } from '@/lib/office-save-queue';
import { useConfirm } from '@/components/ui/dialogs';
import { authFetch } from '@/stores/auth';
import {
  DOCUMENTS_UPDATED_EVENT,
  useDocumentsStore,
  type DocumentsUpdatedDetail,
} from '@/stores/documents';
import { cn } from '@/lib/utils';

/** What a page change did, for the status line (`documents.page.mutation`). */
type MutationAction = 'moved' | 'style' | 'pageBreak' | 'heading' | 'paragraph' | 'duplicated' | 'deleted';

function isGitWriteRaceDetail(detail: string): boolean {
  const lowered = detail.toLowerCase();
  return (
    lowered.includes('pushrejected') ||
    lowered.includes('cannot lock ref') ||
    lowered.includes('but expected') ||
    lowered.includes('git write raced') ||
    lowered.includes('document sync raced') ||
    lowered.includes('document branch sync raced')
  );
}

export default function SectionsEditorPage() {
  const { confirm, dialog: confirmDialog } = useConfirm();
  const t = useTranslations('documents.office.page');
  const tk = useTranslations('documents.page');
  const tc = useTranslations('common');
  const text = useText();
  const nav = useNavText();
  const params = useParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const slug = typeof params?.slug === 'string' ? params.slug : '';
  const setSelectedSlug = useDocumentsStore((s) => s.setSelectedSlug);
  const setSelectedTitle = useDocumentsStore((s) => s.setSelectedTitle);
  const selectedIndex = useDocumentsStore((s) => s.selectedIndex);
  const setSelectedIndex = useDocumentsStore((s) => s.setSelectedIndex);
  const setSectionCount = useDocumentsStore((s) => s.setSectionCount);
  const setOutline = useDocumentsStore((s) => s.setOutline);
  const setReorderOpenDocument = useDocumentsStore((s) => s.setReorderOpenDocument);
  const setEditorMode = useDocumentsStore((s) => s.setEditorMode);
  const setDocumentDirty = useDocumentsStore((s) => s.setDocumentDirty);
  const refreshToken = useDocumentsStore((s) => s.refreshToken);
  const agentWriting = useDocumentsStore((s) => s.agentWriting);
  // A phone reads the document; editing, and so the agent pane, is a computer's (D1).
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
  const [mode, setMode] = useState<DocumentsEditorMode>('preview');
  const [manualEdit, setManualEdit] = useState(false);
  const [holdPreview, setHoldPreview] = useState(false);
  const [mutating, setMutating] = useState(false);
  const creating = useOfficeCreateStore((s) => s.kind === 'document');
  const previewRef = useRef<DocumentsPreviewFrameHandle>(null);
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

  useEffect(() => {
    if (!slug || isPhone) return;
    openDocumentsAgentPane({ slug });
  }, [slug, isPhone]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [slug, setSelectedIndex]);

  useEffect(() => {
    dirtyRef.current = dirty;
    setDocumentDirty(dirty);
  }, [dirty, setDocumentDirty]);

  useEffect(() => {
    htmlRef.current = html;
  }, [html]);

  useEffect(() => {
    manualEditRef.current = manualEdit;
  }, [manualEdit]);

  useEffect(() => {
    return () => {
      useDocumentsStore.getState().setDocumentDirty(false);
    };
  }, []);

  const loadDocument = useCallback(
    async (opts?: { quiet?: boolean; keepEdits?: boolean }): Promise<boolean> => {
      if (!workspaceId || !slug) return false;
      const quiet = Boolean(opts?.quiet);
      const gen = ++loadGenRef.current;
      if (quiet) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const [projRes, documentRes] = await Promise.all([
          authFetch(
            `/api/documents/projects/${encodeURIComponent(slug)}?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
            { cache: 'no-store' },
          ),
          authFetch(
            `/api/documents/projects/${encodeURIComponent(slug)}/document?workspace_id=${encodeURIComponent(workspaceId)}&_=${Date.now()}`,
            { cache: 'no-store' },
          ),
        ]);
        if (gen !== loadGenRef.current) return false;
        if (!projRes.ok || !documentRes.ok) {
          const body = (await (projRes.ok ? documentRes : projRes)
            .json()
            .catch(() => ({}))) as { detail?: unknown };
          throw officeApiError(documentsApiErrorMessage(body.detail, ''), msg('documents.office.page.loadFailed', { noun: 'document' }));
        }
        const proj = (await projRes.json()) as { title: string };
        const document = (await documentRes.json()) as {
          html: string;
          commit_sha?: string;
        };
        if (gen !== loadGenRef.current) return false;
        if (opts?.keepEdits && dirtyRef.current) {
          // Edits made while this load ran: they stay, on the revision they started from.
          setStatus(msg('documents.office.page.updatedOnServer', { noun: 'document' }));
          return false;
        }
        revision.load(document.commit_sha ?? '');
        setTitle(proj.title);
        setHoldPreview(false);
        setHtml(document.html);
        setPreviewHtml(document.html);
        setSelectedIndex(
          clampSectionIndex(
            useDocumentsStore.getState().selectedIndex,
            parseDocumentsOutline(document.html).length,
          ),
        );
        saveQueueRef.current?.load(document.html);
        setDirty(false);
        setSelectedSlug(slug);
        setSelectedTitle(proj.title);
        if (quiet) setStatus(msg('documents.office.page.refreshed', { noun: 'document' }));
        setLoading(false);
        setRefreshing(false);
        // A quiet refresh of the page File → New left must not end that create.
        if (!quiet) clearOfficeCreate();
        return true;
      } catch (e) {
        if (gen !== loadGenRef.current) return false;
        // A quiet refresh of the page File → New left must not end that create.
        if (!quiet) clearOfficeCreate();
        const message = (e as Error).message;
        const shown = officeErrorText(e);
        setError(
          isGitWriteRaceDetail(message)
            ? msg('documents.office.page.syncRaced', { noun: 'document' })
            : shown,
        );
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
      setSelectedIndex,
      revision,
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
    await loadDocument({ quiet: true });
  }, [loadDocument, confirm, t, tc]);

  useEffect(() => {
    void loadDocument({ quiet: false });
  }, [loadDocument]);

  // Auto-refresh when Abi (or store) bumps refreshToken after a sections write tool.
  useEffect(() => {
    if (skipTokenEffectRef.current) {
      skipTokenEffectRef.current = false;
      return;
    }
    if (!refreshToken) return;
    if (dirtyRef.current) {
      setStatus(msg('documents.office.page.updatedOnServer', { noun: 'document' }));
      return;
    }
    void loadDocument({ quiet: true, keepEdits: true });
  }, [refreshToken, loadDocument]);

  useEffect(() => {
    const onUpdated = (event: Event) => {
      const detail = (event as CustomEvent<DocumentsUpdatedDetail>).detail;
      if (detail?.slug && detail.slug !== slug) return;
      useDocumentsStore.getState().requestDocumentRefresh(detail?.slug ?? slug);
    };
    window.addEventListener(DOCUMENTS_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(DOCUMENTS_UPDATED_EVENT, onUpdated);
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

  // One save queue per document: switching documents or unmounting makes in-flight saves stale.
  useEffect(() => {
    if (!workspaceId || !slug) return;
    const queue = createOfficeSaveQueue(async (html: string) => {
      const saved = revision.saving();
      const res = await authFetch(`/api/documents/projects/${encodeURIComponent(slug)}/document`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          workspace_id: workspaceId,
          base: revision.base(),
          html,
          message: `chore(document): update ${slug}`,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: unknown };
        throw officeConflict(res.status, body.detail) ?? officeApiError(documentsApiErrorMessage(body.detail, ''), msg('documents.office.page.saveFailed', { status: res.status }));
      }
      const body = (await res.json()) as { commit_sha?: string };
      saved(body.commit_sha);
      return body;
    });
    saveQueueRef.current = queue;
    setSaving(false);
    return () => {
      queue.dispose();
      if (saveQueueRef.current === queue) saveQueueRef.current = null;
    };
  }, [workspaceId, slug, revision]);

  const save = useCallback(async () => {
    const queue = saveQueueRef.current;
    if (!queue || revision.inConflict()) return;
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
    } else if (outcome.status === 'failed' && !revision.refused(outcome.error)) {
      setError(officeErrorText(outcome.error));
    }
  }, [revision]);

  const saveToMyDrive = useCallback(async () => {
    if (!slug || !html) return;
    setSavingToDrive(true);
    setError(null);
    setStatus(null);
    try {
      const { relativePath } = await copyDocumentToMyDrive({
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

  const deleteSelectedSectionRef = useRef<() => void>(() => {});

  // ⌘/Ctrl+S Save, ⌘/Ctrl+R Refresh (intercept browser reload). Delete section when not typing.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const mod = event.metaKey || event.ctrlKey;
      if (!mod) {
        if (
          event.key === 'Delete' &&
          !manualEditRef.current &&
          !isDocumentsTypingTarget(event.target)
        ) {
          event.preventDefault();
          deleteSelectedSectionRef.current();
        }
        return;
      }
      const key = event.key.toLowerCase();
      if (key === 'p') {
        event.preventDefault();
        event.stopPropagation();
        void previewRef.current?.exportPdf().catch((error: Error) => {
          setError(officeExportError(error, 'PDF'));
        });
        return;
      }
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
      setError(msg('documents.office.export.notReady', { format: 'PDF' }));
      return;
    }
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      await previewRef.current.exportPptx();
      setStatus(msg('documents.office.page.startedFromLive', { format: 'PDF' }));
    } catch (e) {
      setError(officeExportError(e, 'PDF'));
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

  const sections = useMemo(() => parseDocumentsOutline(html), [html]);
  const sectionBlocks = useMemo(() => parseDocumentsSectionOutline(html), [html]);
  const currentIndex = clampSectionIndex(selectedIndex, sections.length);
  const pageMutationsAligned = sections.length === sectionBlocks.length;

  // Publish the section count so the chat pane can tell Abi "section N of M".
  useEffect(() => {
    setSectionCount(sections.length);
  }, [sections.length, setSectionCount]);

  const applyMutation = useCallback(
    async (run: (base: string) => Promise<SectionMutationResult>, action: MutationAction) => {
      if (!workspaceId || !slug) return;
      if (dirtyRef.current) {
        const ok = await confirm({
          title: t('replaceCodeTitle'),
          description: t('replaceCodeDescription', { noun: 'document' }),
          confirmLabel: tc('continue'),
        });
        if (!ok) return;
      }
      setMutating(true);
      setError(null);
      setStatus(null);
      try {
        // A save under way moves the revision this change starts from.
        await saveQueueRef.current?.settled();
        const result = await run(revision.base());
        if (result.commit_sha) revision.load(result.commit_sha);
        if (result.html) {
          setHoldPreview(false);
          setHtml(result.html);
          setPreviewHtml(result.html);
        }
        setSelectedIndex(result.section_index);
        saveQueueRef.current?.load(result.html || htmlRef.current);
        setDirty(false);
        setStatus(msg('documents.page.mutation', { action, index: result.section_index + 1, count: result.section_count }));
      } catch (e) {
        if (!(e instanceof OfficeConflictError)) {
          setError(officeErrorText(e));
        } else if (dirtyRef.current) {
          revision.refused(e);
        } else if (await loadDocument({ quiet: true, keepEdits: true })) {
          // Nothing unsaved to lose: the latest version, as Slides does.
          setStatus(msg('documents.office.conflict.reloaded', { noun: 'document' }));
        }
      } finally {
        setMutating(false);
      }
    },
    [workspaceId, slug, setSelectedIndex, confirm, revision, loadDocument, t, tc],
  );

  useEffect(() => {
    if (!workspaceId || !slug) {
      setOutline(null);
      return;
    }
    setOutline({
      workspaceId,
      slug,
      html: holdPreview ? html : previewHtml || html,
      disabled: mutating || loading || !html,
    });
  }, [workspaceId, slug, previewHtml, html, holdPreview, mutating, loading, setOutline]);

  useEffect(() => {
    setReorderOpenDocument((fromIndex, toIndex) => {
      if (fromIndex === toIndex) return;
      const source = htmlRef.current;
      if (
        parseDocumentsHeadingOutline(source).length !==
        parseDocumentsSectionOutline(source).length
      ) {
        return;
      }
      void applyMutation(
        (base) => reorderSections(workspaceId, slug, base, fromIndex, toIndex),
        'moved',
      );
    });
  }, [workspaceId, slug, applyMutation, setReorderOpenDocument]);

  useEffect(() => {
    return () => {
      setOutline(null);
      setReorderOpenDocument(null);
      setSectionCount(0);
    };
  }, [setOutline, setReorderOpenDocument, setSectionCount]);

  const exportHtml = async () => {
    const live = previewHtml || html;
    if (!live) {
      setError(msg('documents.office.page.emptyExport', { noun: 'document' }));
      return;
    }
    setExporting(true);
    setError(null);
    setStatus(null);
    try {
      const inlined = await resolveDocumentsPreviewAssets(live, workspaceId, slug);
      downloadDocumentsHtml(`${slug || 'document'}.html`, prepareSectionsPreviewHtml(inlined));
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
    }, DOCUMENTS_MANUAL_EDIT_IDLE_MS);
  }, []);

  useEffect(() => {
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    };
  }, []);

  const onManualEditCommit = useCallback(
    (edits: DocumentsTextEdit[]) => {
      if (!Array.isArray(edits) || !edits.length) return;
      const baseline = new Map(
        collectDocumentsTextEdits(htmlRef.current).map((edit) => [edit.path, edit.html]),
      );
      const changed = edits.filter((edit) => {
        const before = baseline.get(edit.path);
        if (before === undefined) return false;
        return sanitizeDocumentsEditHtml(edit.html) !== sanitizeDocumentsEditHtml(before);
      });
      if (!changed.length) return;
      const next = applyDocumentsTextEdits(htmlRef.current, changed);
      if (next === htmlRef.current) return;
      setHoldPreview(true);
      setHtml(next);
      saveQueueRef.current?.edit(next);
      setDirty(true);
      scheduleManualSave();
    },
    [scheduleManualSave],
  );

  const sectionActionsDisabled = mutating || loading || !html;

  const applyParagraphStyle = (style: DocumentParagraphStyleId) => {
    void applyMutation(
      (base) =>
        applyDocumentCommands(workspaceId, slug, base, [
          {
            type: 'update_paragraph_style',
            heading_index: currentIndex,
            style,
          },
        ]),
      'style',
    );
  };

  const insertBlock = (kind: DocumentsInsertKind) => {
    const after = sections.length ? currentIndex : -1;
    const request =
      kind === 'page-break'
        ? { type: 'insert_page_break' as const, after_heading: after }
        : kind === 'heading'
          ? { type: 'insert_heading' as const, after_heading: after, title: tk('newHeading'), level: 2 }
          : { type: 'insert_paragraph' as const, after_heading: after, text: '' };
    const action: MutationAction = kind === 'page-break' ? 'pageBreak' : kind;
    void applyMutation((base) => applyDocumentCommands(workspaceId, slug, base, [request]), action);
  };

  const duplicateSelectedSection = () => {
    const sectionIndex = clampSectionIndex(
      currentIndex,
      parseDocumentsSectionOutline(htmlRef.current).length,
    );
    void applyMutation(
      (base) => duplicateSection(workspaceId, slug, base, sectionIndex),
      'duplicated',
    );
  };

  const deleteSelectedSection = async () => {
    const sectionCount = parseDocumentsSectionOutline(htmlRef.current).length;
    if (sectionCount <= 1) return;
    if (!(await confirm({ title: tk('deleteConfirm') }))) return;
    const sectionIndex = clampSectionIndex(currentIndex, sectionCount);
    void applyMutation(
      (base) => deleteSection(workspaceId, slug, base, sectionIndex),
      'deleted',
    );
  };
  deleteSelectedSectionRef.current = deleteSelectedSection;

  const menuBar = (
    <DocumentsMenuBar
      onNewPresentation={() => {
        pushOfficeCreate(router, 'document', workspaceId);
      }}
      newDisabled={creating}
      onCommit={() => void save()}
      commitDisabled={saving || !dirty || loading || conflict}
      onSaveToMyDrive={() => void saveToMyDrive()}
      saveToMyDriveDisabled={savingToDrive || loading || !html}
      onExportPdf={() => void exportPdf()}
      onExportPptx={() => void exportPptx()}
      onExportHtml={() => void exportHtml()}
      exportDisabled={exporting || loading}
      onInsert={insertBlock}
      insertSectionDisabled={sectionActionsDisabled}
      onDuplicateSection={duplicateSelectedSection}
      duplicateSectionDisabled={
        sectionActionsDisabled || !sectionBlocks.length || !pageMutationsAligned
      }
      onDeleteSection={deleteSelectedSection}
      deleteSectionDisabled={
        sectionActionsDisabled || sectionBlocks.length <= 1 || !pageMutationsAligned
      }
      mode={mode}
      onModeChange={(next) => {
        setMode(next);
        if (next !== 'preview') setManualEdit(false);
      }}
      manualEdit={manualEdit}
      onManualEditChange={setManualEdit}
      manualEditDisabled={sectionActionsDisabled}
      onRefresh={() => void refresh()}
      refreshDisabled={loading || refreshing}
      paragraphStyle={paragraphStyleFromHeadingTag(sections[currentIndex]?.tag)}
      onParagraphStyleChange={applyParagraphStyle}
      paragraphStyleDisabled={sectionActionsDisabled || !sections.length}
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

  if (creating) {
    return (
      <div className="flex h-full flex-col">
        <Header title={tk('newDocument')} nav={menuBar} />
        {confirmDialog}
        <OfficeCreateLoader kind="document" phase="creating" />
        <DocumentsStatusBar />
      </div>
    );
  }

  if (isPhone) {
    return (
      <OfficeReadPage title={title} loading={loading} loader={<OfficeCreateLoader kind="document" phase="opening" />} error={error}>
        <DocumentsPreviewFrame
          read
          html={previewHtml}
          workspaceId={workspaceId}
          slug={slug}
          footer={<OfficeReadFooter noun="document" />}
        />
      </OfficeReadPage>
    );
  }

  if (loading) {
    return (
      <div className="flex h-full flex-col">
        <Header
          title={title || nav.label('documents')}
          subtitle={slug ? `documents/${slug}/document.html` : undefined}
          nav={menuBar}
        />
        {confirmDialog}
        <OfficeCreateLoader kind="document" phase="opening" />
        <DocumentsStatusBar />
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <Header
        title={title}
        subtitle={tk('pageSize')}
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
          noun="document"
          busy={saving || refreshing}
          onLoadLatest={() => void loadDocument({ quiet: true })}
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

      <div className="flex min-h-0 flex-1 flex-col">
        <div className="relative min-h-0 flex-1">
        {/* Keep iframe mounted so PDF export and live preview stay warm. */}
        <div
          className={cn(
            'absolute inset-0',
            mode !== 'preview' && 'invisible pointer-events-none',
          )}
          aria-hidden={mode !== 'preview'}
        >
          <DocumentsPreviewFrame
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
                // Override Monaco save / browser-reload chords for Documents.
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

      <DocumentsStatusBar onRefresh={() => void refresh()} refreshing={refreshing} />
    </div>
  );
}
