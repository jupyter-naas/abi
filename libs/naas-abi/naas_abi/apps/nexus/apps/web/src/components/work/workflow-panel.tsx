'use client';

/**
 * The workflow editor's side panel: it edits the selection (the workflow's settings, a column,
 * one of its agents, or an edge). Each action of the graph is here too: add a column, move it,
 * connect it, add an agent, remove an element. A read-only editor shows the same fields,
 * turned off.
 */
import { forwardRef, useEffect, useId, useState, type ReactNode, type Ref } from 'react';
import { ArrowLeft, ArrowRight, ChevronRight, Lock, Plus, Trash2, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import type { Recipe, RecipeOption, Workflow, WorkflowAgent, WorkflowColumn, WorkflowEdge } from '@/lib/work/types';
import {
  LIMIT_HINT,
  MAX_ID,
  MAX_LABEL,
  MAX_LIMIT,
  MAX_NAME,
  MAX_PROMPT,
  ROLES,
  STARTS,
  addAgent,
  columnIndex,
  columnOf,
  edgeFlags,
  edgeName,
  edgeOf,
  edgeTargets,
  isBackward,
  isFixedId,
  isLimit,
  labelOf,
  profileOfRecipe,
  relabelColumn,
  sameSelection,
  updateAgent,
  updateColumn,
  updateEdge,
  type GraphSelection,
  type WorkflowGraph,
  type WorkflowLimits,
} from '@/lib/work/workflow-graph';
import './workflow-editor.css';

export interface PanelRefusal {
  message: string;
  at: GraphSelection | null;
}

export interface WorkflowPanelProps {
  graph: WorkflowGraph;
  /** The workflow as saved: a column that it has keeps its id. */
  saved: WorkflowGraph | null;
  selection: GraphSelection;
  refusal: PanelRefusal | null;
  limits: WorkflowLimits;
  /** The other workflows of the workspace, for the subtask workflow. */
  others: Workflow[];
  /** The agent profiles that the caller may choose for a recipe. */
  profiles: RecipeOption[];
  /** The profile that each agent provider id names (the engine's map). */
  providers: Record<string, string>;
  /** The recipe of a new agent. */
  newRecipe: Recipe;
  editable: boolean;
  onChange: (graph: WorkflowGraph, selection?: GraphSelection) => void;
  onSelect: (selection: GraphSelection) => void;
  onAddColumn: () => void;
  onMove: (columnId: string, by: -1 | 1) => void;
  onConnect: (from: string, to: string) => void;
  onRemove: (selection: GraphSelection) => void;
  onClose: () => void;
  /** The column's "Connect to" choice: `c` puts the focus there. */
  connectRef?: Ref<HTMLSelectElement>;
}

const KIND_LABEL = { workflow: msg('work.panel.kinds.workflow'), column: msg('work.panel.kinds.column'), agent: msg('work.panel.kinds.agent'), edge: msg('work.panel.kinds.edge') } as const;

export const WorkflowPanel = forwardRef<HTMLElement, WorkflowPanelProps>(function WorkflowPanel(props, ref) {
  const t = useTranslations('work.panel');
  const { graph, selection, refusal, onClose } = props;
  const column =
    selection.kind === 'column'
      ? columnOf(graph, selection.id)
      : selection.kind === 'agent'
        ? columnOf(graph, selection.column)
        : undefined;
  const agent = selection.kind === 'agent' ? column?.agents[selection.index] : undefined;
  const edge = selection.kind === 'edge' ? edgeOf(graph, selection.from, selection.to) : undefined;
  const title =
    selection.kind === 'workflow'
      ? graph.name || t('kinds.workflow')
      : selection.kind === 'column'
        ? column?.label || t('kinds.column')
        : selection.kind === 'agent'
          ? agent?.label || t('kinds.agent')
          : edge
            ? edgeName(graph, edge)
            : t('kinds.edge');
  const here = refusal && refusal.at && sameSelection(refusal.at, selection) ? refusal.message : null;

  return (
    <aside ref={ref} className="work-flow-panel" aria-label={`${translate(KIND_LABEL[selection.kind])}: ${title}`} data-testid="workflow-panel">
      <header className="work-flow-panel-head">
        {selection.kind === 'agent' && column && (
          <Button
            variant="ghost"
            size="icon"
            onClick={() => props.onSelect({ kind: 'column', id: column.id })}
            aria-label={t('backTo', { label: column.label })}
          >
            <ArrowLeft size={16} aria-hidden="true" />
          </Button>
        )}
        <div className="work-flow-panel-title">
          <p className="work-flow-panel-kind">{translate(KIND_LABEL[selection.kind])}</p>
          <h2 className="work-flow-panel-name">{title}</h2>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label={t('close')} title={t('closeKey')}>
          <X size={16} aria-hidden="true" />
        </Button>
      </header>
      <div className="work-flow-panel-body">
        {here && <Notice tone="error">{here}</Notice>}
        {selection.kind === 'workflow' && <WorkflowSettings {...props} />}
        {selection.kind === 'column' && column && <ColumnSettings {...props} column={column} />}
        {selection.kind === 'agent' && column && agent && (
          <AgentSettings {...props} column={column} agent={agent} index={selection.index} />
        )}
        {selection.kind === 'edge' && edge && <EdgeSettings {...props} edge={edge} />}
      </div>
    </aside>
  );
});

function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <section className="work-flow-section">
      <div className="work-flow-section-head">
        <h3 className="work-flow-section-title">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}

/** A labelled box to tick, and what it means. */
function Toggle({
  label,
  detail,
  checked,
  onChange,
  disabled,
}: {
  label: string;
  detail: string;
  checked: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className="work-flow-toggle">
      <Checkbox label={label} checked={checked} onCheckedChange={onChange} disabled={disabled} />
      <p className="work-flow-hint">{detail}</p>
    </div>
  );
}

/**
 * A whole number that may be cleared while typing: what is not one yet is NaN. The field shows
 * the error (`isLimit`), and the editor does not save while one is there (`numberProblem`).
 */
function NumberInput({
  id,
  value,
  onChange,
  disabled,
}: {
  id: string;
  value: number;
  onChange: (value: number) => void;
  disabled?: boolean;
}) {
  const [typed, setTyped] = useState(Number.isNaN(value) ? '' : String(value));
  useEffect(() => {
    if (Number(typed) !== value && !(Number.isNaN(value) && typed === '')) setTyped(Number.isNaN(value) ? '' : String(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);
  return (
    <Input
      id={id}
      type="number"
      inputMode="numeric"
      min={1}
      max={MAX_LIMIT}
      step={1}
      value={typed}
      disabled={disabled}
      aria-invalid={isLimit(value) ? undefined : true}
      className="work-flow-number"
      onChange={(event) => {
        setTyped(event.target.value);
        onChange(/^\d+$/.test(event.target.value) ? Number(event.target.value) : Number.NaN);
      }}
    />
  );
}

function ColumnChoice({
  id,
  graph,
  value,
  onChange,
  disabled,
}: {
  id: string;
  graph: WorkflowGraph;
  value: string | null;
  onChange: (value: string | null) => void;
  disabled?: boolean;
}) {
  const tCommon = useTranslations('common');
  return (
    <Select id={id} value={value ?? ''} disabled={disabled} onChange={(event) => onChange(event.target.value || null)}>
      <option value="">{tCommon('none')}</option>
      {graph.columns.map((column) => (
        <option key={column.id} value={column.id}>
          {column.label || column.id}
        </option>
      ))}
    </Select>
  );
}

function WorkflowSettings({ graph, others, limits, editable, onChange, onAddColumn }: WorkflowPanelProps) {
  const tCommon = useTranslations('common');
  const t = useTranslations('work.panel');
  const id = useId();
  const set = (changes: Partial<WorkflowGraph>) => onChange({ ...graph, ...changes });
  const off = !editable;
  return (
    <>
      <Field label={tCommon('name')} htmlFor={`${id}-name`}>
        <Input id={`${id}-name`} value={graph.name} maxLength={MAX_NAME} disabled={off} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field
        label={t('sendBackLimit')}
        htmlFor={`${id}-sendback`}
        hint={t('sendBackHint', { max: MAX_LIMIT })}
        error={isLimit(graph.send_back_limit) ? undefined : translate(LIMIT_HINT)}
      >
        <NumberInput id={`${id}-sendback`} value={graph.send_back_limit} disabled={off} onChange={(n) => set({ send_back_limit: n })} />
      </Field>
      <Section
        title={t('columnsOf', { count: graph.columns.length, max: limits.columns })}
        action={
          editable ? (
            <Button variant="secondary" size="sm" onClick={onAddColumn} disabled={graph.columns.length >= limits.columns}>
              <Plus size={14} aria-hidden="true" /> {' '}{t('addColumn')}
            </Button>
          ) : undefined
        }
      >
        {graph.default && <p className="work-flow-hint">{t('defaultHint')}</p>}
      </Section>
      <Section title={t('subtasks')}>
        <Field
          label={t('subtaskWorkflow')}
          htmlFor={`${id}-subtasks`}
          hint={t('subtaskWorkflowHint')}
        >
          <Select
            id={`${id}-subtasks`}
            value={graph.subtasks ?? ''}
            disabled={off}
            onChange={(e) => set({ subtasks: e.target.value ? Number(e.target.value) : null })}
          >
            <option value="">{tCommon('none')}</option>
            {others.map((other) => (
              <option key={other.id} value={other.id}>
                {other.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t('go')} htmlFor={`${id}-go`} hint={t('goHint')}>
          <ColumnChoice id={`${id}-go`} graph={graph} value={graph.go} disabled={off} onChange={(go) => set({ go })} />
        </Field>
        <Field label={t('finalReview')} htmlFor={`${id}-final`} hint={t('finalReviewHint')}>
          <ColumnChoice id={`${id}-final`} graph={graph} value={graph.final_review} disabled={off} onChange={(v) => set({ final_review: v })} />
        </Field>
        <Field
          label={t('start')}
          htmlFor={`${id}-start`}
          hint={t('startHint')}
        >
          <ColumnChoice id={`${id}-start`} graph={graph} value={graph.start} disabled={off} onChange={(start) => set({ start })} />
        </Field>
      </Section>
    </>
  );
}

function ColumnSettings({
  graph,
  saved,
  limits,
  newRecipe,
  profiles,
  providers,
  editable,
  column,
  onChange,
  onSelect,
  onMove,
  onConnect,
  onRemove,
  connectRef,
}: WorkflowPanelProps & { column: WorkflowColumn }) {
  const tCommon = useTranslations('common');
  const t = useTranslations('work.panel');
  const id = useId();
  const off = !editable;
  const fixed = isFixedId(saved, column.id);
  const [note, setNote] = useState<string | null>(null);
  // The id as typed: it goes into the draft only while no other column has it.
  const [idText, setIdText] = useState(column.id);
  useEffect(() => setIdText(column.id), [column.id]);
  const taken = idText !== column.id && Boolean(columnOf(graph, idText));
  const set = (changes: Partial<WorkflowColumn>) => onChange(updateColumn(graph, column.id, changes));
  const leaving = graph.edges.filter((e) => e.from === column.id);
  const arriving = graph.edges.filter((e) => e.to === column.id);
  const targets = edgeTargets(graph, column.id);
  const [edgeTo, setEdgeTo] = useState({ from: '', to: '' });
  const chosen = edgeTo.from === column.id && targets.some((t) => t.id === edgeTo.to) ? edgeTo.to : '';
  const at = columnIndex(graph, column.id);
  const connecting = () => {
    if (!chosen) return;
    setEdgeTo({ from: '', to: '' });
    onConnect(column.id, chosen);
  };
  const addingAgent = () => {
    const next = addAgent(graph, column.id, limits, newRecipe);
    if (typeof next === 'string') return setNote(next);
    setNote(null);
    onChange(next, { kind: 'agent', column: column.id, index: column.agents.length });
  };

  return (
    <>
      <Field label={tCommon('label')} htmlFor={`${id}-label`}>
        <Input
          id={`${id}-label`}
          value={column.label}
          maxLength={MAX_LABEL}
          disabled={off}
          onChange={(event) => {
            const next = relabelColumn(graph, column.id, event.target.value, saved);
            onChange(next.graph, { kind: 'column', id: next.id });
          }}
        />
      </Field>
      <Field
        label={t('id')}
        htmlFor={`${id}-id`}
        error={taken ? t('idTaken', { id: idText }) : undefined}
        hint={
          fixed ? (
            <span className="work-flow-fixed">
              <Lock size={12} aria-hidden="true" /> {' '}{t('idFixed')}
            </span>
          ) : (
            t('idHint')
          )
        }
      >
        <Input
          id={`${id}-id`}
          value={idText}
          readOnly={fixed}
          disabled={off}
          spellCheck={false}
          maxLength={MAX_ID}
          className="work-flow-mono"
          onChange={(event) => {
            const next = event.target.value;
            setIdText(next);
            if (next !== column.id && !columnOf(graph, next)) onChange(updateColumn(graph, column.id, { id: next }), { kind: 'column', id: next });
          }}
          onBlur={() => setIdText(column.id)}
        />
      </Field>
      {editable && (
        <div className="work-flow-actions">
          <Button variant="secondary" size="sm" onClick={() => onMove(column.id, -1)} disabled={at <= 0} title="Alt+←">
            <ArrowLeft size={14} aria-hidden="true" /> {' '}{t('moveLeft')}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => onMove(column.id, 1)} disabled={at >= graph.columns.length - 1} title="Alt+→">
            {t('moveRight')}{' '} <ArrowRight size={14} aria-hidden="true" />
          </Button>
        </div>
      )}
      <Section title={t('whatItDoes')}>
        <Toggle
          label={t('incoming')}
          detail={t('incomingHint')}
          checked={column.incoming}
          disabled={off}
          onChange={(incoming) => set({ incoming })}
        />
        <Toggle label={t('lands')} detail={t('landsHint')} checked={column.lands} disabled={off} onChange={(lands) => set({ lands })} />
        {column.lands && (
          <Field
            label={t('refusalLimit')}
            htmlFor={`${id}-refusals`}
            hint={t('refusalHint', { max: MAX_LIMIT })}
            error={isLimit(column.landing_refusal_limit) ? undefined : translate(LIMIT_HINT)}
          >
            <NumberInput
              id={`${id}-refusals`}
              value={column.landing_refusal_limit}
              disabled={off}
              onChange={(n) => set({ landing_refusal_limit: n })}
            />
          </Field>
        )}
        <Toggle
          label={t('pullRequest')}
          detail={t('pullRequestHint')}
          checked={column.pull_request}
          disabled={off}
          onChange={(pull_request) => set({ pull_request })}
        />
        <Toggle label={t('final')} detail={t('finalHint')} checked={column.final} disabled={off} onChange={(final) => set({ final })} />
        <Toggle label={t('splits')} detail={t('splitsHint')} checked={column.split} disabled={off} onChange={(split) => set({ split })} />
      </Section>
      <Section
        title={t('agentsOf', { count: column.agents.length, max: limits.agents_per_column })}
        action={
          editable ? (
            <Button variant="secondary" size="sm" onClick={addingAgent} disabled={column.agents.length >= limits.agents_per_column}>
              <Plus size={14} aria-hidden="true" /> {' '}{t('addAgent')}
            </Button>
          ) : undefined
        }
      >
        {note && <Notice tone="error">{note}</Notice>}
        {column.agents.length ? (
          <ul className="work-flow-list">
            {column.agents.map((agent, index) => (
              <li key={`${index}-${agent.id}`}>
                <button
                  type="button"
                  className="work-flow-list-row"
                  onClick={() => onSelect({ kind: 'agent', column: column.id, index })}
                  aria-label={t('editAgent', { name: agent.label || agent.id })}
                >
                  <span className="work-flow-list-text">
                    <span className="work-flow-list-name">{agent.label || agent.id}</span>
                    <span className="work-flow-hint">
                      {translate(ROLES.find((r) => r.role === agent.role)?.label ?? agent.role)} ·{' '}
                      {translate(STARTS.find((s) => s.start === agent.start)?.label ?? agent.start)} ·{' '}
                      {profileOfRecipe(agent.recipe.provider, profiles, providers)}
                    </span>
                  </span>
                  <ChevronRight size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="work-flow-hint">{t('noAgent')}</p>
        )}
      </Section>
      <Section title={t('edges')}>
        <EdgeList graph={graph} edges={leaving} label={t('goesTo')} onSelect={onSelect} />
        <EdgeList graph={graph} edges={arriving} label={t('comesFrom')} onSelect={onSelect} />
        {editable && (
          <Field label={t('connectTo')} htmlFor={`${id}-connect`} hint={t('connectHint')}>
            <div className="work-flow-actions">
              <Select
                id={`${id}-connect`}
                ref={connectRef}
                value={chosen}
                disabled={!targets.length}
                onChange={(event) => setEdgeTo({ from: column.id, to: event.target.value })}
                onKeyDown={(event) => {
                  if (event.key !== 'Enter' || !chosen) return;
                  event.preventDefault();
                  connecting();
                }}
              >
                <option value="">{targets.length ? t('chooseColumn') : t('allConnected')}</option>
                {targets.map((target) => (
                  <option key={target.id} value={target.id}>
                    {target.label || target.id}
                  </option>
                ))}
              </Select>
              <Button variant="secondary" size="sm" onClick={connecting} disabled={!chosen}>
                <Plus size={14} aria-hidden="true" /> {' '}{t('connect')}
              </Button>
            </div>
          </Field>
        )}
      </Section>
      {editable && (
        <div className="work-flow-remove">
          <Button variant="destructive-ghost" size="sm" onClick={() => onRemove({ kind: 'column', id: column.id })}>
            <Trash2 size={14} aria-hidden="true" /> {' '}{t('removeNamed', { named: column.label ? 'yes' : 'no', name: column.label })}
          </Button>
        </div>
      )}
    </>
  );
}

function EdgeList({
  graph,
  edges,
  label,
  onSelect,
}: {
  graph: WorkflowGraph;
  edges: WorkflowEdge[];
  label: string;
  onSelect: (selection: GraphSelection) => void;
}) {
  const t = useTranslations('work.panel');
  if (!edges.length) return null;
  return (
    <div>
      <p className="work-flow-hint">{label}</p>
      <ul className="work-flow-chips">
        {edges.map((edge) => {
          const flags = edgeFlags(edge);
          return (
            <li key={`${edge.from}->${edge.to}`}>
              <button
                type="button"
                className={isBackward(graph, edge) ? 'work-flow-chip work-flow-chip-back' : 'work-flow-chip'}
                onClick={() => onSelect({ kind: 'edge', from: edge.from, to: edge.to })}
                aria-label={t('editEdge', { name: edgeName(graph, edge) })}
              >
                {edgeName(graph, edge)}
                {flags.length > 0 && <span className="work-flow-chip-flags"> · {flags.join(' · ')}</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function AgentSettings({
  graph,
  profiles,
  providers,
  editable,
  column,
  agent,
  index,
  onChange,
  onRemove,
}: WorkflowPanelProps & { column: WorkflowColumn; agent: WorkflowAgent; index: number }) {
  const tCommon = useTranslations('common');
  const t = useTranslations('work.panel');
  const id = useId();
  const off = !editable;
  const set = (changes: Partial<WorkflowAgent>) => onChange(updateAgent(graph, column.id, index, changes));
  const role = ROLES.find((r) => r.role === agent.role);
  const start = STARTS.find((s) => s.start === agent.start);
  return (
    <>
      <Field label={tCommon('label')} htmlFor={`${id}-label`}>
        <Input id={`${id}-label`} value={agent.label} maxLength={MAX_LABEL} disabled={off} onChange={(e) => set({ label: e.target.value })} />
      </Field>
      <Field label={t('id')} htmlFor={`${id}-id`} hint={t('agentIdHint')}>
        <Input
          id={`${id}-id`}
          value={agent.id}
          maxLength={MAX_ID}
          spellCheck={false}
          disabled={off}
          className="work-flow-mono"
          onChange={(e) => set({ id: e.target.value })}
        />
      </Field>
      <Field label={tCommon('role')} htmlFor={`${id}-role`} hint={role && translate(role.detail)}>
        <Select id={`${id}-role`} value={agent.role} disabled={off} onChange={(e) => set({ role: e.target.value as WorkflowAgent['role'] })}>
          {ROLES.map((r) => (
            <option key={r.role} value={r.role}>
              {translate(r.label)}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t('starts')} htmlFor={`${id}-start`} hint={start && translate(start.detail)}>
        <Select id={`${id}-start`} value={agent.start} disabled={off} onChange={(e) => set({ start: e.target.value as WorkflowAgent['start'] })}>
          {STARTS.map((s) => (
            <option key={s.start} value={s.start}>
              {translate(s.label)}
            </option>
          ))}
        </Select>
      </Field>
      <Section title={t('recipe')}>
        <RecipeFields recipe={agent.recipe} profiles={profiles} providers={providers} disabled={off} onChange={(recipe) => set({ recipe })} />
      </Section>
      {editable && (
        <div className="work-flow-remove">
          <Button variant="destructive-ghost" size="sm" onClick={() => onRemove({ kind: 'agent', column: column.id, index })}>
            <Trash2 size={14} aria-hidden="true" /> {' '}{t('removeAgent', { named: agent.label ? 'yes' : 'no', name: agent.label })}
          </Button>
        </div>
      )}
    </>
  );
}

/**
 * The agent profile that the agent starts, a model of it that the workspace offers, its effort
 * when the profile's program takes one, and the prompt. A new profile goes back to its own
 * model and effort. A profile or a model that the caller may not choose stays as it is saved,
 * marked: the API refuses it only when it is chosen again. A recipe that names an agent provider
 * (`claude`) shows the profile that the engine's map gives it, and keeps its provider until
 * another profile is chosen.
 */
export function RecipeFields({
  recipe,
  profiles,
  providers,
  disabled,
  onChange,
}: {
  recipe: Recipe;
  profiles: RecipeOption[];
  providers?: Record<string, string>;
  disabled?: boolean;
  onChange: (recipe: Recipe) => void;
}) {
  const t = useTranslations('work.panel');
  const tCommon = useTranslations('common');
  const id = useId();
  const profile = profileOfRecipe(recipe.provider, profiles, providers);
  const option = profiles.find((p) => p.id === profile);
  const models = option?.models ?? [];
  const efforts = option?.efforts ?? [];
  return (
    <div className="work-flow-recipe" role="group" aria-label={t('recipe')}>
      <Field
        label={t('profile')}
        htmlFor={`${id}-profile`}
        hint={option ? undefined : t('profileNotYours')}
      >
        <Select
          id={`${id}-profile`}
          value={profile}
          disabled={disabled}
          onChange={(e) => onChange({ ...recipe, provider: e.target.value, model: null, effort: null })}
        >
          {!option && <option value={profile}>{profile || tCommon('none')}</option>}
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field
        label={t('model')}
        htmlFor={`${id}-model`}
        hint={
          option && !models.length
            ? t('modelNotOffered')
            : undefined
        }
      >
        <Select
          id={`${id}-model`}
          value={recipe.model ?? ''}
          disabled={disabled}
          onChange={(e) => onChange({ ...recipe, model: e.target.value || null })}
        >
          <option value="">{t('profileModel')}</option>
          {recipe.model && !models.includes(recipe.model) && <option value={recipe.model}>{recipe.model}</option>}
          {models.map((model) => (
            <option key={model} value={model}>
              {model}
            </option>
          ))}
        </Select>
      </Field>
      {(efforts.length > 0 || recipe.effort) && (
        <Field label={t('effort')} htmlFor={`${id}-effort`}>
          <Select
            id={`${id}-effort`}
            value={recipe.effort ?? ''}
            disabled={disabled}
            onChange={(e) => onChange({ ...recipe, effort: e.target.value || null })}
          >
            <option value="">{t('default')}</option>
            {recipe.effort && !efforts.includes(recipe.effort) && <option value={recipe.effort}>{recipe.effort}</option>}
            {efforts.map((effort) => (
              <option key={effort} value={effort}>
                {effort}
              </option>
            ))}
          </Select>
        </Field>
      )}
      <Field label={t('prompt')} htmlFor={`${id}-prompt`} hint={t('promptHint')}>
        <Textarea
          id={`${id}-prompt`}
          value={recipe.prompt}
          maxLength={MAX_PROMPT}
          disabled={disabled}
          className="work-flow-prompt"
          onChange={(e) => onChange({ ...recipe, prompt: e.target.value })}
        />
      </Field>
    </div>
  );
}

function EdgeSettings({ graph, editable, edge, onChange, onRemove }: WorkflowPanelProps & { edge: WorkflowEdge }) {
  const t = useTranslations('work.panel');
  const tCommon = useTranslations('common');
  const id = useId();
  const off = !editable;
  const backward = isBackward(graph, edge);
  const set = (changes: Partial<Omit<WorkflowEdge, 'from' | 'to'>>) => onChange(updateEdge(graph, edge.from, edge.to, changes));
  return (
    <>
      <p className="work-flow-hint">
        <span className={backward ? 'work-flow-direction work-flow-direction-back' : 'work-flow-direction'}>
          {backward ? t('backward') : t('forward')}
        </span>{' '}{t('fromTo', { from: labelOf(graph, edge.from), to: labelOf(graph, edge.to) })}
      </p>
      <fieldset className="work-flow-by" disabled={off}>
        <legend className="work-flow-section-title">{t('whoMoves')}</legend>
        {(
          [
            ['agents', tCommon('agents'), t('agentsHint')],
            ['you', t('onlyYou'), t('onlyYouHint')],
          ] as const
        ).map(([by, label, detail]) => (
          <label key={by} className="work-flow-radio">
            <input type="radio" name={`${id}-by`} value={by} checked={edge.by === by} onChange={() => set({ by })} />
            <span>
              {label}
              <span className="work-flow-hint"> {detail}</span>
            </span>
          </label>
        ))}
        <p className="work-flow-hint">{t('youAlways')}</p>
      </fieldset>
      <Toggle label={t('needsNote')} detail={t('needsNoteHint')} checked={edge.note} disabled={off} onChange={(note) => set({ note })} />
      <Toggle
        label={t('approves')}
        detail={backward ? t('approvesForwardOnly') : t('approvesHint')}
        checked={edge.approves}
        disabled={off || (backward && !edge.approves)}
        onChange={(approves) => set({ approves })}
      />
      <Toggle
        label={t('limit')}
        detail={t('limitHint')}
        checked={edge.limit !== null}
        disabled={off}
        onChange={(on) => set({ limit: on ? 3 : null })}
      />
      {edge.limit !== null && (
        <Field
          label={t('times')}
          htmlFor={`${id}-limit`}
          error={isLimit(edge.limit) ? undefined : t('limitOff', { hint: translate(LIMIT_HINT) })}
        >
          <NumberInput id={`${id}-limit`} value={edge.limit} disabled={off} onChange={(limit) => set({ limit })} />
        </Field>
      )}
      {editable && (
        <div className="work-flow-remove">
          <Button variant="destructive-ghost" size="sm" onClick={() => onRemove({ kind: 'edge', from: edge.from, to: edge.to })}>
            <Trash2 size={14} aria-hidden="true" /> {' '}{t('removeEdge')}
          </Button>
        </div>
      )}
    </>
  );
}
