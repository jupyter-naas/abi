'use client';

/**
 * The workflow editor: the graph (`WorkflowCanvas`) and the side panel (`WorkflowPanel`) on
 * one draft of the workflow. Save sends the draft with the version that the draft started
 * from (`workflow-draft.ts`), not that of a newer read: a 409 says that someone else saved and
 * reads the workflow again; a 422 selects and flags the element that the refusal names.
 *
 * The editor is read only without `UpdateWorkflow` on the workflow, on a phone (with a
 * notice), and while a save runs: what it saves is the draft as it was sent. It does not save
 * while a number field is not a number (`numberProblem`). The keys are in `workflowEditorShortcuts`.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Plus, RotateCcw, Save } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { useShortcuts } from '@/components/work/work-shortcuts';
import type { WorkApi } from '@/lib/work/api';
import type { Recipe, Workflow, WorkflowOptions } from '@/lib/work/types';
import {
  WORKFLOW,
  addColumn,
  arrowSelection,
  connect,
  moveColumn,
  numberProblem,
  removeSelected,
  selectedColumn,
  selectionExists,
  type GraphSelection,
  type WorkflowGraph,
} from '@/lib/work/workflow-graph';
import { draftOf, edited, isDirty, readArrived, versionToSend, type WorkflowDraft } from '@/lib/work/workflow-draft';
import { workflowEditorShortcuts } from '@/lib/work/workflow-keys';
import { saveWorkflow } from '@/lib/work/workflow-save';
import { WorkflowCanvas } from './workflow-canvas';
import { WorkflowPanel, type PanelRefusal } from './workflow-panel';
import './workflow-editor.css';

export interface WorkflowEditorProps {
  api: Pick<WorkApi, 'updateWorkflow'>;
  workspaceId: string;
  workflow: Workflow;
  /** What the editor offers (the limits, the agent profiles); null when it could not be read. */
  options: WorkflowOptions | null;
  /** The other workflows of the workspace. */
  others: Workflow[];
  /** The caller may change the workflow (`UpdateWorkflow`), on a screen that is not a phone. */
  editable: boolean;
  /** A save stored a new version. */
  onSaved: (workflow: Workflow) => void;
  /** Read the workflow again (after a 409): the next read replaces the draft. */
  onReload: () => void;
}

export function WorkflowEditor({ api, workspaceId, workflow, options, others, editable, onSaved, onReload }: WorkflowEditorProps) {
  const t = useTranslations('work.editor');
  const tCommon = useTranslations('common');
  const [state, setState] = useState<WorkflowDraft>(() => draftOf(workflow));
  const draft = state.draft;
  // The read that the draft started from: a column that it has keeps its id.
  const saved = state.base.graph;
  // A save in flight: the draft does not change until it ends.
  const savingRef = useRef(false);
  const setDraft = useCallback((next: WorkflowGraph | ((current: WorkflowGraph) => WorkflowGraph)) => {
    if (savingRef.current) return;
    setState((current) => edited(current, typeof next === 'function' ? next(current.draft) : next));
  }, []);
  const [selection, setSelection] = useState<GraphSelection>(WORKFLOW);
  const [panelOpen, setPanelOpen] = useState(false);
  const [apiRefusal, setRefusal] = useState<PanelRefusal | null>(null);
  // A save was asked while a number field is not a number: it shows until the field is one.
  const [numberAsked, setNumberAsked] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const panel = useRef<HTMLElement>(null);
  const connectField = useRef<HTMLSelectElement>(null);
  const focusAfter = useRef<'field' | 'connect' | null>(null);
  const dirty = isDirty(state);
  const limits = options?.limits ?? null;
  const canEdit = editable && limits !== null;
  // What may change the draft now: not while a save runs.
  const canChange = canEdit && !saving;
  const problem = numberProblem(draft);
  const refusal: PanelRefusal | null = apiRefusal ?? (numberAsked && problem ? problem : null);

  // A new read of the workflow: the draft follows it while it has no change of its own.
  const lastRead = useRef(workflow);
  useEffect(() => {
    if (lastRead.current === workflow) return;
    lastRead.current = workflow;
    setState((current) => readArrived(current, workflow));
  }, [workflow]);

  // A selection that the draft no longer has goes back to the workflow.
  useEffect(() => {
    if (!selectionExists(draft, selection)) setSelection(WORKFLOW);
  }, [draft, selection]);

  // The panel takes the focus that Enter or `c` asked for, once it shows the selection.
  useEffect(() => {
    if (!panelOpen || !focusAfter.current) return;
    const wanted = focusAfter.current;
    focusAfter.current = null;
    const target =
      wanted === 'connect'
        ? connectField.current
        : panel.current?.querySelector<HTMLElement>('.work-flow-panel-body input, .work-flow-panel-body select, .work-flow-panel-body textarea');
    target?.focus();
  });

  // Leaving with changes that are not saved asks first.
  useEffect(() => {
    if (!dirty) return;
    const onLeave = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener('beforeunload', onLeave);
    return () => window.removeEventListener('beforeunload', onLeave);
  }, [dirty]);

  const newRecipe: Recipe = useMemo(() => {
    const first = options?.profiles[0]?.id ?? saved.columns.flatMap((c) => c.agents)[0]?.recipe.provider ?? '';
    return { provider: first, model: null, effort: null, prompt: '' };
  }, [options, saved]);

  const change = useCallback(
    (next: WorkflowGraph, nextSelection?: GraphSelection) => {
      setDraft(next);
      if (nextSelection) setSelection(nextSelection);
    },
    [setDraft],
  );

  const select = useCallback((next: GraphSelection) => {
    setSelection(next);
    setNotice(null);
  }, []);

  const edit = (next: GraphSelection = selection) => {
    setSelection(next);
    setPanelOpen(true);
    focusAfter.current = 'field';
  };

  const move = (columnId: string, by: number) => {
    if (!canChange) return;
    setDraft((current) => moveColumn(current, columnId, by));
  };

  const join = (from: string, to: string) => {
    if (!canChange) return;
    const next = connect(draft, from, to);
    if (typeof next === 'string') return setNotice(next);
    setNotice(null);
    change(next, { kind: 'edge', from, to });
    setPanelOpen(true);
  };

  const remove = (target: GraphSelection = selection) => {
    if (!canChange) return;
    const next = removeSelected(draft, target);
    if (typeof next === 'string') return setNotice(next);
    setNotice(null);
    change(next.graph, next.selection);
  };

  const add = () => {
    if (!canChange || !limits) return;
    const next = addColumn(draft, limits, selectedColumn(selection));
    if (typeof next === 'string') return setNotice(next);
    setNotice(null);
    change(next.graph, { kind: 'column', id: next.id });
    setPanelOpen(true);
  };

  // Discard starts again from the newest read.
  const discard = () => {
    setState(draftOf(lastRead.current));
    setRefusal(null);
    setNotice(null);
  };

  const save = async () => {
    if (!canEdit || !dirty || savingRef.current) return;
    if (problem) {
      setNumberAsked(true);
      setSelection(problem.at);
      setPanelOpen(true);
      return;
    }
    setNumberAsked(false);
    savingRef.current = true;
    setSaving(true);
    setNotice(null);
    let outcome: Awaited<ReturnType<typeof saveWorkflow>>;
    try {
      outcome = await saveWorkflow(api, workspaceId, workflow.id, draft, versionToSend(state));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
    if (outcome.kind === 'saved') {
      setRefusal(null);
      lastRead.current = outcome.workflow;
      setState(draftOf(outcome.workflow));
      onSaved(outcome.workflow);
      toast({ title: t('saved', { name: outcome.workflow.name }), tone: 'success' });
    } else if (outcome.kind === 'conflict') {
      setRefusal(null);
      setNotice(outcome.message);
      // The draft starts again from the newest read, and the next read replaces it: changes
      // start from what the other person saved.
      setState(draftOf(lastRead.current));
      onReload();
    } else if (outcome.kind === 'invalid') {
      setRefusal({ message: outcome.message, at: outcome.at });
      if (outcome.at) {
        setSelection(outcome.at);
        setPanelOpen(true);
      }
    } else {
      setRefusal({ message: outcome.message, at: null });
    }
  };

  useShortcuts(
    workflowEditorShortcuts(
      {
        select: (arrow) => select(arrowSelection(draft, selection, arrow)),
        edit: () => edit(),
        move: (by) => {
          const id = selectedColumn(selection);
          if (id) move(id, by);
        },
        connect: () => {
          const id = selection.kind === 'edge' ? selection.from : selectedColumn(selection);
          if (!id || !canChange) return;
          setSelection({ kind: 'column', id });
          setPanelOpen(true);
          focusAfter.current = 'connect';
        },
        remove: () => remove(),
        save: () => void save(),
        close: () => setPanelOpen(false),
      },
      canChange,
    ),
  );

  const flagged = refusal?.at ?? null;
  const columns = draft.columns.length;

  return (
    <div className="work-flow-editor" data-testid="workflow-editor" data-dirty={dirty ? 'true' : 'false'}>
      <div className="work-flow-bar" role="toolbar" aria-label={t('title')}>
        <span className="work-flow-bar-count">
          {columns} {columns === 1 ? 'column' : 'columns'}
          {limits ? ` of ${limits.columns}` : ''} · {draft.edges.length} {draft.edges.length === 1 ? 'edge' : 'edges'}
        </span>
        {dirty && <span className="work-flow-bar-dirty">{t('notSaved')}</span>}
        <div className="work-flow-bar-end">
          <Button variant="ghost" size="sm" onClick={() => edit(WORKFLOW)}>
            {tCommon('settings')}
          </Button>
          {canEdit && (
            <>
              <Button variant="secondary" size="sm" onClick={add} disabled={!canChange || !limits || columns >= limits.columns}>
                <Plus size={14} aria-hidden="true" /> {' '}{t('addColumn')}
              </Button>
              <Button variant="ghost" size="sm" onClick={discard} disabled={!dirty || saving}>
                <RotateCcw size={14} aria-hidden="true" /> {' '}{t('discard')}
              </Button>
              <Button
                size="sm"
                onClick={() => void save()}
                disabled={!dirty || saving || problem !== null}
                title={problem ? problem.message : t('saveKey')}
              >
                <Save size={14} aria-hidden="true" /> {saving ? tCommon('saving') : tCommon('save')}
              </Button>
            </>
          )}
        </div>
      </div>
      {notice && <Notice className="work-flow-notice">{notice}</Notice>}
      {refusal && (
        <Notice tone="error" className="work-flow-notice">
          {refusal.message}
          {refusal.at && (
            <Button variant="link" size="sm" className="work-flow-show" onClick={() => edit(refusal.at ?? WORKFLOW)}>
              {t('showIt')}
            </Button>
          )}
        </Notice>
      )}
      <div className={panelOpen ? 'work-flow-main work-flow-main-panel' : 'work-flow-main'}>
        <WorkflowCanvas
          graph={draft}
          selection={selection}
          flagged={flagged}
          editable={canChange}
          onSelect={select}
          onEdit={edit}
          onMove={move}
          onConnect={join}
        />
        {panelOpen && (
          <WorkflowPanel
            ref={panel}
            graph={draft}
            saved={saved}
            selection={selectionExists(draft, selection) ? selection : WORKFLOW}
            refusal={refusal}
            limits={limits ?? { columns: columns, agents_per_column: 0 }}
            others={others}
            profiles={options?.profiles ?? []}
            providers={options?.providers ?? {}}
            newRecipe={newRecipe}
            editable={canChange}
            onChange={change}
            onSelect={select}
            onAddColumn={add}
            onMove={move}
            onConnect={join}
            onRemove={remove}
            onClose={() => setPanelOpen(false)}
            connectRef={connectField}
          />
        )}
      </div>
    </div>
  );
}

