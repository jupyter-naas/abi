'use client';

import { useCallback, useEffect, useState } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Loader2, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useNavText } from '@/components/shell/nav-registry';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/ui/page-header';
import { Header } from '@/components/shell/header';
import { OfficeNewDialog } from '@/components/office/office-index-gallery';
import { OfficeProjectsDatabase } from '@/components/office/office-projects-database';
import {
  OfficePreview,
  officeOpenValue,
  parseOfficeOpen,
  type OfficeOpenTarget,
} from '@/components/office/office-preview';
import { invalidateOfficeCover } from '@/components/office/office-cover-thumb';
import { SHEETS_KIND } from '@/components/office/office-kinds';
import { SHEETS_COVER_FIT } from '@/components/sheets/sheets-preview-fit';
import { SheetsMenuBar } from '@/components/sheets/sheets-menu-bar';
import { SheetsStatusBar } from '@/components/office/office-status-bar';
import {
  openSheetsAgentPane,
  sheetsApiErrorMessage,
  startNewWorkbook,
} from '@/lib/create-sheets-project';
import { partitionSheetsProjects, patchSheetsProject } from '@/lib/sheets-project-actions';
import type { SheetsSeedTemplate } from '@/lib/sheets-templates';
import { peekOfficeProjects, peekOfficeTemplates, readOfficeProjects, readOfficeTemplates } from '@/lib/office-lists';
import {
  SHEETS_DECK_UPDATED_EVENT,
  useSheetsStore,
  type SheetsProject,
} from '@/stores/sheets';
import '@/app/workspace/[workspaceId]/chat/components/chat-components.css';

/** Templates as the gallery reads them: every list present. */
function withTemplateParts(rows: SheetsSeedTemplate[]): SheetsSeedTemplate[] {
  return rows.map((row) => ({ ...row, sheets: row.sheets ?? [], assets: row.assets ?? [] }));
}

export default function SheetsIndexPage() {
  const t = useTranslations('sheets.index');
  const nav = useNavText();
  const name = nav.label('sheets');
  const params = useParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const base = `/workspace/${workspaceId}/sheets`;
  // The lists held for the workspace show at once (no spinner); `load` refreshes them when old.
  const [projects, setProjects] = useState<SheetsProject[]>(
    () => peekOfficeProjects<SheetsProject>('sheets', workspaceId)?.data ?? [],
  );
  const [templates, setTemplates] = useState<SheetsSeedTemplate[]>(() =>
    withTemplateParts(peekOfficeTemplates<SheetsSeedTemplate>('sheets', workspaceId)?.data ?? []),
  );
  const [loading, setLoading] = useState(() => !peekOfficeProjects('sheets', workspaceId));
  // "+ New …": where to start from, in a dialog.
  const [chooserOpen, setChooserOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const setSelectedSlug = useSheetsStore((s) => s.setSelectedSlug);
  const setSelectedTitle = useSheetsStore((s) => s.setSelectedTitle);
  // `?open=`: the preview of an item or a template, in the page (as Apps).
  const searchParams = useSearchParams();
  const open = parseOfficeOpen(searchParams?.get('open'));
  const setOpen = useCallback(
    (target: OfficeOpenTarget | null) =>
      router.replace(target ? `${base}?open=${encodeURIComponent(officeOpenValue(target))}` : base),
    [router, base],
  );
  const openInEditor = useCallback(
    (slug: string, title: string) => {
      setSelectedSlug(slug);
      setSelectedTitle(title);
      openSheetsAgentPane({ slug, title });
      router.push(`${base}/${slug}`);
    },
    [router, base, setSelectedSlug, setSelectedTitle],
  );
  const { active, archived } = partitionSheetsProjects(projects);
  // The title's badge: what the database below holds.
  const badge = t('badge', { count: active.length, archived: archived.length });

  const onCreateFromTemplate = useCallback(
    async (templateId?: string) => {
      if (!workspaceId || creating) return;
      setCreating(true);
      setError(null);
      try {
        await startNewWorkbook(workspaceId, (href) => router.push(href), templateId);
      } catch (e) {
        setError(sheetsApiErrorMessage((e as Error).message, '') || t('createFailed'));
        setCreating(false);
      }
    },
    [workspaceId, creating, router, t],
  );

  const load = useCallback(
    async (opts?: { quiet?: boolean; force?: boolean }) => {
      if (!workspaceId) return;
      const held = peekOfficeProjects<SheetsProject>('sheets', workspaceId);
      const heldTemplates = peekOfficeTemplates<SheetsSeedTemplate>('sheets', workspaceId);
      if (held) {
        setProjects(held.data);
        setLoading(false);
        setError(null);
      }
      if (heldTemplates) setTemplates(withTemplateParts(heldTemplates.data));
      if (held?.fresh && heldTemplates?.fresh && !opts?.force) return;
      // With a list shown, the read runs in the background: no spinner, no error banner over it.
      const quiet = Boolean(opts?.quiet) || !!held;
      if (!quiet) {
        setLoading(true);
        setError(null);
      }
      try {
        const [projRes, tmplRes] = await Promise.all([
          readOfficeProjects('sheets', workspaceId, { force: opts?.force }),
          readOfficeTemplates('sheets', workspaceId, { force: opts?.force }),
        ]);
        if (!projRes.ok) {
          const body = (await projRes.json().catch(() => ({}))) as { detail?: unknown };
          throw new Error(sheetsApiErrorMessage(body.detail, `Failed (${projRes.status})`));
        }
        setProjects((await projRes.json()) as SheetsProject[]);
        if (tmplRes.ok) {
          const body = (await tmplRes.json()) as SheetsSeedTemplate[];
          setTemplates(withTemplateParts(body));
        }
      } catch (e) {
        if (!quiet) setError((e as Error).message);
      } finally {
        if (!quiet) setLoading(false);
      }
    },
    [workspaceId],
  );

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onUpdated = (event: Event) => {
      const slug = (event as CustomEvent<{ slug?: string }>).detail?.slug;
      invalidateOfficeCover('sheets', workspaceId, slug);
      void load({ quiet: true });
    };
    window.addEventListener(SHEETS_DECK_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(SHEETS_DECK_UPDATED_EVENT, onUpdated);
  }, [load, workspaceId]);

  const renameProject = useCallback(
    async (project: SheetsProject, title: string) => {
      setProjects((current) =>
        current.map((row) => (row.slug === project.slug ? { ...row, title } : row)),
      );
      try {
        await patchSheetsProject(workspaceId, project.slug, { title });
      } catch (e) {
        setError((e as Error).message);
        void load({ quiet: true });
      }
    },
    [workspaceId, load],
  );

  const archiveProject = useCallback(
    async (project: SheetsProject) => {
      const nextArchived = !project.archived;
      setProjects((current) =>
        current.map((row) =>
          row.slug === project.slug ? { ...row, archived: nextArchived } : row,
        ),
      );
      try {
        await patchSheetsProject(workspaceId, project.slug, { archived: nextArchived });
      } catch (e) {
        setError((e as Error).message);
        void load({ quiet: true });
      }
    },
    [workspaceId, load],
  );

  return (
    <div className="flex h-full flex-col">
      <Header
        title={name}
        nav={<SheetsMenuBar onNewWorkbook={() => setChooserOpen(true)} />}
      />

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {error}
        </div>
      )}

      {/* As Datasets: title, subtitle and badge, then the templates and the database. */}
      <div className="flex-1 space-y-4 overflow-auto px-6 pb-8 pt-4">
        {open && !loading ? (
          <OfficePreview
            kind={SHEETS_KIND}
            fit={SHEETS_COVER_FIT}
            workspaceId={workspaceId}
            target={open}
            projects={projects}
            templates={templates}
            backLabel={name}
            creating={creating}
            onBack={() => setOpen(null)}
            onOpenItem={openInEditor}
            onUseTemplate={(templateId) => void onCreateFromTemplate(templateId)}
          />
        ) : (
          <>
            <PageHeader
              title={name}
              description={t('description')}
              badge={loading ? undefined : badge}
              actions={
                <Button size="sm" disabled={creating} onClick={() => setChooserOpen(true)}>
                  <Plus size={14} aria-hidden="true" />
                  {t('new')}
                </Button>
              }
            />
            {loading ? (
              <div className="flex items-center justify-center py-20 text-sm text-muted-foreground">
                <Loader2 size={16} className="mr-2 animate-spin" />
                {t('loading')}
              </div>
            ) : (
              <OfficeProjectsDatabase
                kind={SHEETS_KIND}
                fit={SHEETS_COVER_FIT}
                workspaceId={workspaceId}
                projects={projects}
                templates={templates}
                onOpen={(project) => setOpen({ type: 'item', slug: project.slug })}
                onPreviewTemplate={(id) => setOpen({ type: 'template', id })}
                onRename={(project, title) => void renameProject(project, title)}
                onArchive={(project) => void archiveProject(project)}
                onCreate={(templateId) => void onCreateFromTemplate(templateId)}
                creating={creating}
              />
            )}
          </>
        )}
      </div>
      <OfficeNewDialog
        kind={SHEETS_KIND}
        open={chooserOpen}
        templates={templates}
        creating={creating}
        onClose={() => setChooserOpen(false)}
        onSelect={(templateId) => {
          setChooserOpen(false);
          void onCreateFromTemplate(templateId);
        }}
      />
      <SheetsStatusBar />
    </div>
  );
}
