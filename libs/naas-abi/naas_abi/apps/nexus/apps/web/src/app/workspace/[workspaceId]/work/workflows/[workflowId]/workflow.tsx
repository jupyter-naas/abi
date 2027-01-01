'use client';

/**
 * /workspace/<id>/work/workflows/<workflow>: the workflow editor. It reads the workflow with
 * what the caller may do on it (`allowed`), and what the editor offers (`workflow-options`:
 * the limits, the agent profiles for the recipes). It reads the workflow again when a change
 * names the workflows: the draft follows while it has no change of its own. The view is in the
 * address (`?view=graph`; the stages without it).
 *
 * Read only without `UpdateWorkflow`, and while the editor's options cannot be read (with a notice).
 */
import { useCallback, useEffect, useState } from 'react';
import { useParams, usePathname, useRouter, useSearchParams } from 'next/navigation';
import { FileQuestion } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { EmptyState } from '@/components/ui/empty-state';
import { LoadError, Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { useWorkflowActions } from '@/components/work/use-workflow-actions';
import { WorkflowEditor } from '@/components/work/workflow-editor';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { replaceQuery } from '@/lib/router-navigation';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { may, type Workflow, type WorkflowOptions } from '@/lib/work/types';
import type { EditorView } from '@/lib/work/workflow-keys';
import { workWorkflowsPath } from '../../lib/work-route';
import '../../work.css';
import './workflow.css';

export default function WorkWorkflowRoute() {
  const t = useTranslations('work.workflow');
  const tWork = useTranslations('work');
  const { workflowId: raw } = useParams<{ workflowId: string }>();
  const workflowId = /^[1-9][0-9]{0,15}$/.test(raw ?? '') ? Number(raw) : null;
  const shared = useWorkspaceWork();
  const phone = useIsMobile();
  const router = useRouter();
  const pathname = usePathname();
  const view: EditorView = useSearchParams()?.get('view') === 'graph' ? 'graph' : 'stages';
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [error, setError] = useState<{ text: string; gone: boolean } | null>(null);
  const [options, setOptions] = useState<WorkflowOptions | null>(null);
  const [optionsError, setOptionsError] = useState<string | null>(null);
  const [optionReads, setOptionReads] = useState(0);
  const [reads, setReads] = useState(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);
  const actions = useWorkflowActions(shared, {
    onDefault: reload,
    onDeleted: () => shared && router.push(workWorkflowsPath(shared.workspaceId)),
  });
  const api = shared?.api ?? null;
  const workspaceId = shared?.workspaceId ?? null;

  useEffect(() => {
    setWorkflow(null);
    setError(null);
  }, [workflowId]);

  useEffect(() => {
    if (!api || !workspaceId || workflowId === null) return;
    const controller = new AbortController();
    api.workflow(workspaceId, workflowId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        setWorkflow((kept) => (kept && kept.id === read.id && kept.version > read.version ? kept : read));
        setError(null);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const gone = isWorkError(err, 'not_found') || isWorkError(err, 'forbidden');
        setError({ text: errorMessage(err), gone });
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, workflowId, reads]);

  useEffect(() => {
    if (!api || !workspaceId) return;
    const controller = new AbortController();
    api.workflowOptions(workspaceId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        setOptions(read);
        setOptionsError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setOptionsError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, optionReads]);

  useWorkEvents((event) => {
    if (event.type === 'sync' || readsOf(event.change).workflows) reload();
  });

  if (!shared) return null;
  const allowed = workflow ? may(workflow.allowed, 'UpdateWorkflow') : false;
  const others = (shared.workflows ?? []).filter((other) => other.id !== workflowId);

  return (
    <div className="work-page" data-testid="work-workflow">
      <Header title={tWork('board.title')} subtitle={workflow?.name ?? t('workflow')} />
      {workflowId === null || error?.gone ? (
        <EmptyState
          className="work-workflow-gone"
          icon={<FileQuestion size={28} aria-hidden="true" />}
          title={t('notHere')}
          description={t('notHereDetail')}
        />
      ) : !workflow ? (
        <div className="work-workflow-read">
          {error ? (
            <LoadError onRetry={reload}>{error.text}</LoadError>
          ) : (
            <SkeletonGroup label={t('loading')}>
              {[0, 1, 2, 3, 4].map((row) => (
                <Skeleton key={row} className="h-14 w-full" />
              ))}
            </SkeletonGroup>
          )}
        </div>
      ) : (
        <WorkflowEditor
          key={workflow.id}
          api={shared.api}
          workspaceId={shared.workspaceId}
          workflow={workflow}
          options={options}
          others={others}
          editable={allowed && !optionsError}
          phone={phone}
          view={view}
          onView={(next) => replaceQuery(router, next === 'graph' ? `${pathname}?view=graph` : pathname)}
          listHref={workWorkflowsPath(shared.workspaceId)}
          menu={(dirty) => actions.itemsOf(workflow, dirty)}
          onSaved={(stored) => setWorkflow(stored)}
          onReload={reload}
        >
          {error && <LoadError onRetry={reload}>{error.text}</LoadError>}
          {actions.problem && <Notice tone="error">{actions.problem}</Notice>}
          {!allowed && <Notice>{t('readOnly')}</Notice>}
          {allowed && optionsError && (
            <LoadError onRetry={() => setOptionReads((n) => n + 1)}>{t('optionsFailed', { error: optionsError })}</LoadError>
          )}
        </WorkflowEditor>
      )}
      {actions.dialog}
    </div>
  );
}
