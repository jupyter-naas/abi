'use client';

/**
 * The workflow editor: the same draft as the list of its stages (`WorkflowStages`) and as a graph
 * (`WorkflowCanvas`), and the side sheet that edits the selection (`WorkflowPanel`). Another view keeps
 * the selection. Save sends the draft with the version that the draft started from
 * (`workflow-draft.ts`), not that of a newer read: a 409 says that someone else saved and reads the
 * workflow again; a 422 selects and flags the element that the refusal names.
 *
 * The editor is read only without `UpdateWorkflow` on the workflow, and while a save runs: what it
 * saves is the draft as it was sent. It does not save while a number field is not a number
 * (`numberProblem`). On a phone it shows the stages, and the sheet takes the screen. The keys are in
 * `workflowEditorShortcuts`. Leaving with changes that are not saved asks first (`LeaveGuard`).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { ChevronRight, List, MoreHorizontal, Plus, Settings, Workflow as GraphIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { LeaveGuard } from '@/components/shell/leave-guard';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Notice } from '@/components/ui/notice';
import { Tabs } from '@/components/ui/tabs';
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
import { workflowEditorShortcuts, type EditorView } from '@/lib/work/workflow-keys';
import { saveWorkflow } from '@/lib/work/workflow-save';
import { WorkflowCanvas, stageCard } from './workflow-canvas';
import { WorkflowPanel, type PanelRefusal } from './workflow-panel';
import { WorkflowStages, stageRow } from './workflow-stages';
import './workflow-editor.css';

/** What the sheet gives the focus to; `refused`: the field that a save refused, else the sheet, which says why. */
type SheetFocus = 'sheet' | 'field' | 'refused' | 'connect';

export interface WorkflowEditorProps {
  api: Pick<WorkApi, 'updateWorkflow'>;
  workspaceId: string;
  workflow: Workflow;
  /** What the editor offers (the limits, the agent profiles); null when it could not be read. */
  options: WorkflowOptions | null;
  /** The other workflows of the workspace. */
  others: Workflow[];
  /** The caller may change the workflow (`UpdateWorkflow`). */
  editable: boolean;
  /** A phone: the stages alone, and the actions in reach of a thumb. */
  phone?: boolean;
  view: EditorView;
  onView: (view: EditorView) => void;
  /** The page of the workflows. */
  listHref: string;
  /** The actions on the whole workflow; `dirty`: it has changes that are not saved. */
  menu: (dirty: boolean) => MenuEntry[];
  /** What the page says of it (read only, a read that failed). */
  children?: ReactNode;
  /** A save stored a new version. */
  onSaved: (workflow: Workflow) => void;
  /** Read the workflow again (after a 409): the next read replaces the draft. */
  onReload: () => void;
}

export function WorkflowEditor({ api, workspaceId, workflow, options, others, editable, phone = false, view: wantedView, onView, listHref, menu, children, onSaved, onReload }: WorkflowEditorProps) {
  const view: EditorView = phone ? 'stages' : wantedView;
  const t = useTranslations('work.editor');
  const tCommon = useTranslations('common');
  const tList = useTranslations('work.workflows');
  const tCanvas = useTranslations('work.canvas');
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
  // Where the sheet takes the focus: a new object for each ask, also for the selection that it shows already.
  const [focusAsked, setFocusAsked] = useState<{ on: SheetFocus } | null>(null);
  const panel = useRef<HTMLElement>(null);
  const connectField = useRef<HTMLSelectElement>(null);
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

  // The sheet takes the focus that Enter, `c` or a click on a row asked for, once it shows the selection.
  useEffect(() => {
    if (!focusAsked) return;
    const wanted = focusAsked.on;
    const field = (which = '') => panel.current?.querySelector<HTMLElement>(`.work-flow-panel-body :is(input, select, textarea)${which}`);
    const target =
      wanted === 'connect' ? connectField.current : wanted === 'field' ? field() : (wanted === 'refused' && field('[aria-invalid="true"]')) || panel.current;
    target?.focus({ preventScroll: target === panel.current });
    if (target instanceof HTMLInputElement) target.select();
  }, [focusAsked]);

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

  /** The sheet shows it. The focus goes to its first field (a key), to the refused one, to the sheet (a row), or stays (the graph). */
  const open = useCallback(
    (next: GraphSelection, focus: SheetFocus | null = null) => {
      select(next);
      setPanelOpen(true);
      setFocusAsked(focus && { on: focus });
    },
    [select],
  );

  /** The focus goes back to the row or the card of the selection. */
  const focusStage = (target: GraphSelection = selection) => {
    const id = target.kind === 'edge' ? target.from : selectedColumn(target);
    if (id) requestAnimationFrame(() => (view === 'stages' ? stageRow(id) : stageCard(id))?.focus());
  };

  const close = () => {
    if (!panelOpen) return;
    setPanelOpen(false);
    focusStage();
  };

  const move = (columnId: string, by: number) => {
    if (!canChange) return;
    setDraft((current) => moveColumn(current, columnId, by));
    // The row is the same button at its new place: it keeps the focus when it had it.
    if (view === 'stages' && document.activeElement === stageRow(columnId)) focusStage({ kind: 'column', id: columnId });
  };

  const join = (from: string, to: string) => {
    if (!canChange) return;
    const next = connect(draft, from, to);
    if (typeof next === 'string') return setNotice(next);
    setNotice(null);
    change(next);
    open({ kind: 'edge', from, to });
  };

  const remove = (target: GraphSelection = selection) => {
    if (!canChange) return;
    const next = removeSelected(draft, target);
    if (typeof next === 'string') return setNotice(next);
    setNotice(null);
    change(next.graph, next.selection);
    // On a phone the sheet covers the list: what is removed is gone from it, so the list shows.
    if (phone && target.kind === 'column') setPanelOpen(false);
    else if (!panelOpen) focusStage(next.selection);
    else if (panel.current?.contains(document.activeElement)) setFocusAsked({ on: 'sheet' });
  };

  const add = () => {
    if (!canChange || !limits) return;
    const next = addColumn(draft, limits, selectedColumn(selection));
    if (typeof next === 'string') return setNotice(next);
    setNotice(null);
    change(next.graph);
    open({ kind: 'column', id: next.id }, 'field');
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
      open(problem.at, 'refused');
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
      if (outcome.at) open(outcome.at, 'refused');
    } else {
      setRefusal({ message: outcome.message, at: null });
    }
  };

  useShortcuts(
    workflowEditorShortcuts(
      {
        select: (arrow) => {
          const next = arrowSelection(draft, selection, arrow);
          select(next);
          // In the graph the focus can be on the canvas: it then stays there.
          if (view === 'stages' || document.activeElement?.closest('.react-flow__node')) focusStage(next);
        },
        edit: () => open(selection, 'field'),
        move: (by) => {
          const id = selectedColumn(selection);
          if (id) move(id, by);
        },
        connect: () => {
          const id = selection.kind === 'edge' ? selection.from : selectedColumn(selection);
          if (id && canChange) open({ kind: 'column', id }, 'connect');
        },
        remove: () => remove(),
        save: () => void save(),
        close,
      },
      canChange,
      view,
    ),
  );

  const flagged = refusal?.at ?? null;
  const columns = draft.columns.length;
  const items = menu(dirty);
  // The header of a phone has no room for it beside a long name.
  if (phone && canEdit) items.unshift({ id: 'discard', label: t('discard'), disabled: !dirty || saving, onSelect: discard });
  const settings = (
    <Button variant="ghost" size="sm" onClick={() => open(WORKFLOW, 'sheet')} aria-label={phone ? tCommon('settings') : undefined}>
      <Settings size={14} aria-hidden="true" />
      {phone ? null : tCommon('settings')}
    </Button>
  );
  const addStage = canEdit && (
    <Button variant={phone ? 'secondary' : 'ghost'} size="sm" onClick={add} disabled={!canChange || columns >= limits.columns}>
      <Plus size={14} aria-hidden="true" />
      {t('addStage')}
    </Button>
  );
  const saveButton = canEdit && (
    <Button size="sm" onClick={() => void save()} disabled={!dirty || saving} title={t('saveKey')}>
      {saving ? tCommon('saving') : tCommon('save')}
    </Button>
  );

  return (
    <div className="work-flow-editor" data-testid="workflow-editor" data-dirty={dirty ? 'true' : 'false'}>
      <LeaveGuard on={dirty} />
      <div className="work-flow-main">
        <header className="work-flow-head">
          <div className="work-flow-name">
            <span className="work-flow-crumb">
              <Link href={listHref}>{tCommon('workflows')}</Link>
              <ChevronRight size={14} aria-hidden="true" />
            </span>
            <h2 className="own-direction" dir="auto">
              {workflow.name}
            </h2>
            {workflow.default && <Badge>{tList('default')}</Badge>}
          </div>
          {dirty && (
            <span className="work-flow-dirty" role="status">
              {t('notSaved')}
            </span>
          )}
          {phone && settings}
          {canEdit && !phone && (
            <Button variant="ghost" size="sm" onClick={discard} disabled={!dirty || saving}>
              {t('discard')}
            </Button>
          )}
          {!phone && saveButton}
          {items.length > 0 && (
            <Menu
              items={items}
              align="end"
              testId="work-workflow-menu"
              trigger={
                <Button variant="ghost" size="icon" aria-label={t('actions')}>
                  <MoreHorizontal size={16} aria-hidden="true" />
                </Button>
              }
            />
          )}
        </header>
        {!phone && (
          <div className="work-flow-views">
            <Tabs<EditorView>
              label={t('views.label')}
              value={view}
              onChange={onView}
              className="border-b-0"
              items={[
                { id: 'stages', label: t('views.stages'), icon: <List size={14} aria-hidden="true" /> },
                { id: 'graph', label: t('views.graph'), icon: <GraphIcon size={14} aria-hidden="true" /> },
              ]}
            />
            <span className="work-flow-views-end">
              {settings}
              {addStage}
            </span>
          </div>
        )}
        <div className="work-flow-notices">
          {children}
          {notice && <Notice>{notice}</Notice>}
          {refusal && (
            <Notice
              tone="error"
              action={
                refusal.at ? (
                  <Button variant="secondary" size="sm" onClick={() => open(refusal.at ?? WORKFLOW, 'refused')}>
                    {t('showIt')}
                  </Button>
                ) : undefined
              }
            >
              {refusal.message}
            </Notice>
          )}
        </div>
        {view === 'stages' ? (
          <div className="work-flow-scroll">
            <WorkflowStages graph={draft} selection={selection} flagged={flagged} onSelect={select} onOpen={(next) => open(next, 'sheet')} />
          </div>
        ) : (
          <>
            <WorkflowCanvas
              graph={draft}
              selection={selection}
              flagged={flagged}
              editable={canChange}
              onSelect={select}
              onOpen={open}
              onMove={move}
              onConnect={join}
            />
            {canEdit && <p className="work-flow-canvas-hint">{tCanvas('hint')}</p>}
          </>
        )}
        {phone && canEdit && (
          <div className="work-flow-foot">
            {addStage}
            {saveButton}
          </div>
        )}
      </div>
      {panelOpen && (
        <WorkflowPanel
          ref={panel}
          graph={draft}
          saved={saved}
          selection={selectionExists(draft, selection) ? selection : WORKFLOW}
          refusal={refusal}
          limits={limits ?? { columns, agents_per_column: 0 }}
          others={others}
          profiles={options?.profiles ?? []}
          providers={options?.providers ?? {}}
          newRecipe={newRecipe}
          editable={canChange}
          onChange={change}
          onSelect={(next) => open(next, 'sheet')}
          onMove={move}
          onConnect={join}
          onRemove={remove}
          onClose={close}
          connectRef={connectField}
        />
      )}
    </div>
  );
}
