'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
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
import { SLIDES_KIND } from '@/components/office/office-kinds';
import { SLIDES_COVER_FIT } from '@/components/slides/slides-preview-fit';
import { SlidesMenuBar } from '@/components/slides/slides-menu-bar';
import { SlidesStatusBar } from '@/components/office/office-status-bar';
import { OfficeCreateLoader } from '@/components/office/office-create-loader';
import { pushOfficeCreate, useOfficeCreateStore } from '@/components/office/office-create-state';
import { openSlidesAgentPane, slidesApiErrorMessage } from '@/lib/create-slides-project';
import { useOfficeListRecovery, withOfficeListRetry } from '@/lib/office-list-retry';
import { pickPaneOfficeAgent } from '@/lib/pick-workspace-default-agent';
import { partitionSlidesProjects, patchSlidesProject } from '@/lib/slides-project-actions';
import type { SlidesSeedTemplate } from '@/lib/slides-templates';
import { useAgentsStore } from '@/stores/agents';
import { peekOfficeProjects, peekOfficeTemplates, readOfficeProjects, readOfficeTemplates } from '@/lib/office-lists';
import { useWorkspaceStore } from '@/stores/workspace';
import {
  SLIDES_DECK_UPDATED_EVENT,
  useSlidesStore,
  type SlidesProject,
} from '@/stores/slides';
import '@/app/workspace/[workspaceId]/chat/components/chat-components.css';

/** Templates as the gallery reads them: every list present. */
function withTemplateParts(rows: SlidesSeedTemplate[]): SlidesSeedTemplate[] {
  return rows.map((row) => ({ ...row, slides: row.slides ?? [], assets: row.assets ?? [] }));
}

export default function SlidesIndexPage() {
  const t = useTranslations('slides.index');
  const nav = useNavText();
  const name = nav.label('slides');
  const params = useParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const base = `/workspace/${workspaceId}/slides`;
  // The lists held for the workspace show at once (no spinner); `load` refreshes them when old.
  const [projects, setProjects] = useState<SlidesProject[]>(
    () => peekOfficeProjects<SlidesProject>('slides', workspaceId)?.data ?? [],
  );
  const [templates, setTemplates] = useState<SlidesSeedTemplate[]>(() =>
    withTemplateParts(peekOfficeTemplates<SlidesSeedTemplate>('slides', workspaceId)?.data ?? []),
  );
  const [loading, setLoading] = useState(() => !peekOfficeProjects('slides', workspaceId));
  // "+ New …": where to start from, in a dialog.
  const [chooserOpen, setChooserOpen] = useState(false);
  const creating = useOfficeCreateStore((s) => s.kind === 'deck');
  const [error, setError] = useState<string | null>(null);
  const setSelectedSlug = useSlidesStore((s) => s.setSelectedSlug);
  const setSelectedTitle = useSlidesStore((s) => s.setSelectedTitle);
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
      openSlidesAgentPane({ slug, title });
      router.push(`${base}/${slug}`);
    },
    [router, base, setSelectedSlug, setSelectedTitle],
  );
  const { active, archived } = partitionSlidesProjects(projects);
  // The title's badge: what the database below holds.
  const badge = t('badge', { count: active.length, archived: archived.length });
  const loadGen = useRef(0);

  const onCreateFromTemplate = useCallback(
    (templateId?: string) => {
      pushOfficeCreate(router, 'deck', workspaceId, templateId);
    },
    [workspaceId, router],
  );

  const load = useCallback(
    async (opts?: { quiet?: boolean; force?: boolean }) => {
      if (!workspaceId) return;
      const gen = ++loadGen.current;
      const held = peekOfficeProjects<SlidesProject>('slides', workspaceId);
      const heldTemplates = peekOfficeTemplates<SlidesSeedTemplate>('slides', workspaceId);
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
        await withOfficeListRetry(async () => {
          const [projRes, tmplRes] = await Promise.all([
            readOfficeProjects('slides', workspaceId, { force: opts?.force }),
            readOfficeTemplates('slides', workspaceId, { force: opts?.force }),
          ]);
          if (gen !== loadGen.current) return;
          if (!projRes.ok) {
            const body = (await projRes.json().catch(() => ({}))) as { detail?: unknown };
            throw new Error(slidesApiErrorMessage(body.detail, `Failed (${projRes.status})`));
          }
          setProjects((await projRes.json()) as SlidesProject[]);
          setError(null);
          if (tmplRes.ok) {
            const body = (await tmplRes.json()) as SlidesSeedTemplate[];
            setTemplates(withTemplateParts(body));
          }
        });
      } catch (e) {
        if (gen !== loadGen.current) return;
        if (!quiet) setError((e as Error).message);
      } finally {
        if (gen === loadGen.current && !quiet) setLoading(false);
      }
    },
    [workspaceId],
  );

  useEffect(() => {
    setProjects([]);
    void load();
  }, [load]);

  useOfficeListRecovery(load, error);

  // Rebind Slides on the index even when the chat pane is closed. The pane
  // ChatInterface is unmounted then, so a leftover Documents bind would
  // otherwise persist until a deck is opened.
  useEffect(() => {
    const agents = useAgentsStore.getState().agents;
    const slides = pickPaneOfficeAgent(agents, { onSlides: true });
    if (slides && useWorkspaceStore.getState().paneAgent !== slides.id) {
      useWorkspaceStore.getState().setPaneAgent(slides.id);
    }
  }, [workspaceId]);

  useEffect(() => {
    const onUpdated = (event: Event) => {
      const slug = (event as CustomEvent<{ slug?: string }>).detail?.slug;
      invalidateOfficeCover('slides', workspaceId, slug);
      void load({ quiet: true });
    };
    window.addEventListener(SLIDES_DECK_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(SLIDES_DECK_UPDATED_EVENT, onUpdated);
  }, [load, workspaceId]);

  const renameProject = useCallback(
    async (project: SlidesProject, title: string) => {
      setProjects((current) =>
        current.map((row) => (row.slug === project.slug ? { ...row, title } : row)),
      );
      try {
        await patchSlidesProject(workspaceId, project.slug, { title });
      } catch (e) {
        setError((e as Error).message);
        void load({ quiet: true });
      }
    },
    [workspaceId, load],
  );

  const archiveProject = useCallback(
    async (project: SlidesProject) => {
      const nextArchived = !project.archived;
      setProjects((current) =>
        current.map((row) =>
          row.slug === project.slug ? { ...row, archived: nextArchived } : row,
        ),
      );
      try {
        await patchSlidesProject(workspaceId, project.slug, { archived: nextArchived });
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
        nav={
          <SlidesMenuBar
            onNewPresentation={() => setChooserOpen(true)}
            newDisabled={creating}
          />
        }
      />

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {error}
        </div>
      )}

      {creating ? (
        <OfficeCreateLoader kind="deck" phase="creating" />
      ) : (
        // As Datasets: title, subtitle and badge, then the templates and the database.
        <div className="flex-1 space-y-4 overflow-auto px-6 pb-8 pt-4">
          {open && !loading ? (
            <OfficePreview
              kind={SLIDES_KIND}
              fit={SLIDES_COVER_FIT}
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
                  <Loader2 size={16} className="me-2 animate-spin" />
                  {t('loading')}
                </div>
              ) : (
                <OfficeProjectsDatabase
                  kind={SLIDES_KIND}
                  fit={SLIDES_COVER_FIT}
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
      )}
      <OfficeNewDialog
        kind={SLIDES_KIND}
        open={chooserOpen}
        templates={templates}
        creating={creating}
        onClose={() => setChooserOpen(false)}
        onSelect={(templateId) => {
          setChooserOpen(false);
          void onCreateFromTemplate(templateId);
        }}
      />
      <SlidesStatusBar />
    </div>
  );
}
