'use client';

/**
 * The side sheet of the workflow editor: it edits the selection (the settings of the workflow, a
 * stage, one of its agents, or a link). Each action of the two views is here too: move a stage,
 * connect it, add an agent, remove an element. A read-only editor shows the same fields, turned off.
 */
import { forwardRef, useEffect, useId, useState, type ReactNode, type Ref } from 'react';
import { Bot, ChevronLeft, ChevronRight, CornerDownRight, Plus, Undo2, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { translate } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Fold } from '@/components/ui/fold';
import { Input, Select, Textarea } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { SideSheet } from '@/components/ui/side-sheet';
import { Switch } from '@/components/ui/switch';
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
  edgeOf,
  edgeTargets,
  edgesFrom,
  isBackward,
  isFixedId,
  isLimit,
  labelOf,
  profileOfRecipe,
  relabelColumn,
  retarget,
  sameSelection,
  updateAgent,
  updateColumn,
  updateEdge,
  type GraphSelection,
  type WorkflowGraph,
  type WorkflowLimits,
} from '@/lib/work/workflow-graph';
import { arrivalWords, linkWords } from '@/lib/work/workflow-words';
import './workflow-editor.css';

export interface PanelRefusal {
  message: string;
  at: GraphSelection | null;
}

export interface WorkflowPanelProps {
  graph: WorkflowGraph;
  /** The workflow as saved: a stage that it has keeps its id. */
  saved: WorkflowGraph | null;
  selection: GraphSelection;
  refusal: PanelRefusal | null;
  limits: WorkflowLimits;
  /** The other workflows of the workspace, for the workflow of the subtasks. */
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
  onMove: (columnId: string, by: -1 | 1) => void;
  onConnect: (from: string, to: string) => void;
  onRemove: (selection: GraphSelection) => void;
  onClose: () => void;
  /** The stage's "Connect to" choice: `c` puts the focus there. */
  connectRef?: Ref<HTMLSelectElement>;
}

export const WorkflowPanel = forwardRef<HTMLElement, WorkflowPanelProps>(function WorkflowPanel(props, ref) {
  const t = useTranslations('work.panel');
  const { graph, selection, refusal, onClose, onSelect } = props;
  const column = selection.kind === 'column' ? columnOf(graph, selection.id) : selection.kind === 'agent' ? columnOf(graph, selection.column) : undefined;
  const agent = selection.kind === 'agent' ? column?.agents[selection.index] : undefined;
  const edge = selection.kind === 'edge' ? edgeOf(graph, selection.from, selection.to) : undefined;
  const title = edge
    ? linkWords(graph, edge)
    : agent
      ? agent.label || agent.id
      : column && selection.kind === 'column'
        ? column.label || column.id
        : t('settings');
  const about = edge
    ? t('linkOf', { stage: labelOf(graph, edge.from) })
    : agent && column
      ? t('agentOf', { stage: column.label || column.id })
      : column
        ? t('stageOf', { at: columnIndex(graph, column.id) + 1, total: graph.columns.length })
        : graph.name;
  const stage = edge ? edge.from : agent && column ? column.id : null;
  const here = refusal && refusal.at && sameSelection(refusal.at, selection) ? refusal.message : null;

  return (
    <SideSheet
      ref={ref}
      label={`${title}, ${about}`}
      testId="workflow-panel"
      className="work-flow-panel w-[340px] max-w-[46%] phone:max-w-none"
      // The page's own key does not act in a field.
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.nativeEvent.isComposing) return;
        if ((event.target as Element).matches('input, textarea, select')) onClose();
      }}
    >
      <header className="work-flow-panel-head">
        {stage && (
          <Button variant="ghost" size="icon" onClick={() => onSelect({ kind: 'column', id: stage })} aria-label={t('backTo', { label: labelOf(graph, stage) })}>
            <ChevronLeft size={16} aria-hidden="true" />
          </Button>
        )}
        <div className="work-flow-panel-title">
          <h2 className="own-direction" dir="auto">
            {title}
          </h2>
          <p className="own-direction" dir="auto">
            {about}
          </p>
        </div>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label={t('close')} title={t('closeKey')}>
          <X size={16} aria-hidden="true" />
        </Button>
      </header>
      <div className="work-flow-panel-body">
        {here && <Notice tone="error">{here}</Notice>}
        {selection.kind === 'workflow' && <WorkflowSettings {...props} />}
        {selection.kind === 'column' && column && <StageSettings {...props} column={column} />}
        {selection.kind === 'agent' && column && agent && (
          <AgentSettings key={`agent:${column.id}:${selection.index}`} {...props} column={column} agent={agent} index={selection.index} />
        )}
        {edge && <LinkSettings {...props} edge={edge} />}
      </div>
    </SideSheet>
  );
});

/**
 * The closed line of the internal name: it opens when a save refuses the name of this element, which
 * is the field to correct. The API names the element, not the field: its words say "id".
 */
function useInternalName(refusal: PanelRefusal | null, here: GraphSelection, id: string) {
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState<{ refusal: PanelRefusal; id: string } | null>(null);
  const mine = refusal?.at && sameSelection(refusal.at, here) && /\bid\b/.test(refusal.message) ? refusal : null;
  if (mine && seen?.refusal !== mine) {
    setSeen({ refusal: mine, id });
    setOpen(true);
  }
  // Until the name changes. The notice of the sheet can be out of sight above the field.
  const error = mine && seen?.refusal === mine && seen.id === id ? mine.message : undefined;
  return { open, setOpen, error };
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="work-flow-section">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

/** What is on or off, and what it means. */
function Option({
  label,
  detail,
  checked,
  onChange,
  disabled,
  reason,
}: {
  label: string;
  detail: string;
  checked: boolean;
  onChange: (on: boolean) => void;
  disabled?: boolean;
  /** Why it cannot change, in place of what it means. */
  reason?: string;
}) {
  return (
    <div className="work-flow-option">
      <div>
        <p>{label}</p>
        <p className="work-flow-hint">{reason ?? detail}</p>
      </div>
      <Switch label={label} checked={checked} onChange={onChange} disabled={disabled} reason={reason} className="mt-0.5" />
    </div>
  );
}

/**
 * A whole number that may be cleared while typing: what is not one yet is NaN, or `none` where an empty
 * field means no limit. The field shows the error (`isLimit`), and the editor does not save while one
 * is there (`numberProblem`).
 */
function NumberInput({
  id,
  value,
  onChange,
  disabled,
  none,
}: {
  id: string;
  value: number | null;
  onChange: (value: number | null) => void;
  disabled?: boolean;
  /** What the empty field says; without it, the field must have a number. */
  none?: string;
}) {
  const written = value === null || Number.isNaN(value) ? '' : String(value);
  const [typed, setTyped] = useState(written);
  useEffect(() => {
    // A value from elsewhere (Discard, another link): not what is typed here, which may be no number yet.
    if (written && Number(typed) !== value) setTyped(written);
    else if (value === null) setTyped('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);
  return (
    <Input
      id={id}
      inputMode="numeric"
      autoComplete="off"
      value={typed}
      placeholder={none}
      disabled={disabled}
      aria-invalid={value === null || isLimit(value) ? undefined : true}
      className="work-flow-number"
      onChange={(event) => {
        const text = event.target.value.trim();
        setTyped(event.target.value);
        onChange(none !== undefined && !text ? null : /^\d+$/.test(text) ? Number(text) : Number.NaN);
      }}
    />
  );
}

function StageChoice({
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

function WorkflowSettings({ graph, saved, others, editable, onChange }: WorkflowPanelProps) {
  const tCommon = useTranslations('common');
  const t = useTranslations('work.panel');
  const tList = useTranslations('work.workflows');
  const id = useId();
  const set = (changes: Partial<WorkflowGraph>) => onChange({ ...graph, ...changes });
  const off = !editable;
  const isDefault = Boolean(saved?.default);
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
        <NumberInput id={`${id}-sendback`} value={graph.send_back_limit} disabled={off} onChange={(n) => set({ send_back_limit: n ?? Number.NaN })} />
      </Field>
      <Field label={t('subtaskWorkflow')} htmlFor={`${id}-subtasks`} hint={t('subtaskWorkflowHint')}>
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
        <StageChoice id={`${id}-go`} graph={graph} value={graph.go} disabled={off} onChange={(go) => set({ go })} />
      </Field>
      <Field label={t('finalReview')} htmlFor={`${id}-final`} hint={t('finalReviewHint')}>
        <StageChoice id={`${id}-final`} graph={graph} value={graph.final_review} disabled={off} onChange={(v) => set({ final_review: v })} />
      </Field>
      <Field label={t('start')} htmlFor={`${id}-start`} hint={t('startHint')}>
        <StageChoice id={`${id}-start`} graph={graph} value={graph.start} disabled={off} onChange={(start) => set({ start })} />
      </Field>
      <Option
        label={t('isDefault')}
        detail={t('defaultHint')}
        checked={graph.default}
        disabled={off || isDefault}
        reason={isDefault && !off ? tList('anotherDefault') : undefined}
        onChange={(on) => set({ default: on })}
      />
    </>
  );
}

function StageSettings({
  graph,
  saved,
  limits,
  newRecipe,
  profiles,
  providers,
  editable,
  refusal,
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
  // The id as typed: it goes into the draft only while no other stage has it.
  const [idText, setIdText] = useState(column.id);
  useEffect(() => setIdText(column.id), [column.id]);
  const name = useInternalName(refusal, { kind: 'column', id: column.id }, column.id);
  const taken = idText !== column.id && Boolean(columnOf(graph, idText));
  const set = (changes: Partial<WorkflowColumn>) => onChange(updateColumn(graph, column.id, changes));
  const leaving = edgesFrom(graph, column.id);
  const arriving = graph.edges.filter((e) => e.to === column.id);
  const targets = edgeTargets(graph, column.id);
  const [chosenTo, setChosenTo] = useState('');
  useEffect(() => {
    setChosenTo('');
    setNote(null);
  }, [column.id]);
  const chosen = targets.some((target) => target.id === chosenTo) ? chosenTo : '';
  const at = columnIndex(graph, column.id);
  const connecting = () => {
    if (!chosen) return;
    setChosenTo('');
    onConnect(column.id, chosen);
  };
  const addingAgent = () => {
    const next = addAgent(graph, column.id, limits, newRecipe);
    if (typeof next === 'string') return setNote(next);
    setNote(null);
    onChange(next, { kind: 'agent', column: column.id, index: column.agents.length });
  };
  const full = column.agents.length >= limits.agents_per_column;
  const links = (edges: WorkflowEdge[], words: (edge: WorkflowEdge) => string) => (
    <ul className="work-flow-lines">
      {edges.map((edge) => {
        const Icon = isBackward(graph, edge) ? Undo2 : CornerDownRight;
        return (
          <li key={`${edge.from}->${edge.to}`}>
            <button type="button" className="touch-target" onClick={() => onSelect({ kind: 'edge', from: edge.from, to: edge.to })}>
              <Icon size={14} aria-hidden="true" className="rtl-mirror" />
              <span>{words(edge)}</span>
              <ChevronRight size={14} aria-hidden="true" />
            </button>
          </li>
        );
      })}
    </ul>
  );

  return (
    <>
      <Field label={tCommon('name')} htmlFor={`${id}-label`}>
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
      <Section title={t('agents')}>
        {note && <Notice tone="error">{note}</Notice>}
        {column.agents.length ? (
          <ul className="work-flow-lines">
            {column.agents.map((agent, index) => (
              <li key={`${index}-${agent.id}`}>
                <button
                  type="button"
                  className="touch-target"
                  onClick={() => onSelect({ kind: 'agent', column: column.id, index })}
                  aria-label={t('editAgent', { name: agent.label || agent.id })}
                >
                  <Bot size={14} aria-hidden="true" />
                  <span>
                    <span className="own-direction" dir="auto">
                      {agent.label || agent.id}
                    </span>
                    <small>
                      {[
                        translate(ROLES.find((r) => r.role === agent.role)?.label ?? agent.role),
                        translate(STARTS.find((s) => s.start === agent.start)?.label ?? agent.start),
                        recipeWords(agent.recipe, profiles, providers),
                      ].join(' · ')}
                    </small>
                  </span>
                  <ChevronRight size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="work-flow-hint">{t('noAgent')}</p>
        )}
        {editable && (
          <Button variant="secondary" size="sm" onClick={addingAgent} disabled={full} title={full ? t('agentsFull', { max: limits.agents_per_column }) : undefined}>
            <Plus size={14} aria-hidden="true" />
            {t('addAgent')}
          </Button>
        )}
      </Section>
      <Section title={t('goesTo')}>
        {leaving.length > 0 ? links(leaving, (edge) => linkWords(graph, edge)) : <p className="work-flow-hint">{t('noLinkOn')}</p>}
        {editable && (
          <Field label={t('connectTo')} htmlFor={`${id}-connect`} hint={<span className="phone:hidden">{t('connectHint')}</span>}>
            <div className="work-flow-pair">
              <Select
                id={`${id}-connect`}
                ref={connectRef}
                value={chosen}
                disabled={!targets.length}
                onChange={(event) => setChosenTo(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key !== 'Enter' || !chosen) return;
                  event.preventDefault();
                  connecting();
                }}
              >
                <option value="">{targets.length ? t('chooseStage') : t('allConnected')}</option>
                {targets.map((target) => (
                  <option key={target.id} value={target.id}>
                    {target.label || target.id}
                  </option>
                ))}
              </Select>
              <Button variant="secondary" onClick={connecting} disabled={!chosen}>
                {t('connect')}
              </Button>
            </div>
          </Field>
        )}
      </Section>
      {arriving.length > 0 && <Section title={t('comesFrom')}>{links(arriving, (edge) => arrivalWords(graph, edge))}</Section>}
      <Section title={t('inThisStage')}>
        <Option label={t('incoming')} detail={t('incomingHint')} checked={column.incoming} disabled={off} onChange={(incoming) => set({ incoming })} />
        <Option label={t('split')} detail={t('splitHint')} checked={column.split} disabled={off} onChange={(split) => set({ split })} />
        <Option
          label={t('goHere')}
          detail={t('goHint')}
          checked={graph.go === column.id}
          disabled={off}
          onChange={(on) => onChange({ ...graph, go: on ? column.id : null })}
        />
        <Option label={t('pullRequest')} detail={t('pullRequestHint')} checked={column.pull_request} disabled={off} onChange={(pull_request) => set({ pull_request })} />
        <Option label={t('lands')} detail={t('landsHint')} checked={column.lands} disabled={off} onChange={(lands) => set({ lands })} />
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
              onChange={(n) => set({ landing_refusal_limit: n ?? Number.NaN })}
            />
          </Field>
        )}
        <Option label={t('final')} detail={t('finalHint')} checked={column.final} disabled={off} onChange={(final) => set({ final })} />
      </Section>
      <Fold summary={t('internalNameIs', { id: column.id })} className="work-flow-internal" open={name.open} onOpenChange={name.setOpen}>
        <Field
          label={t('internalName')}
          htmlFor={`${id}-id`}
          error={taken ? t('idTaken', { id: idText }) : name.error}
          hint={fixed ? t('idFixed') : t('idHint')}
          className="[&>label]:sr-only"
        >
          <Input
            id={`${id}-id`}
            value={idText}
            readOnly={fixed}
            aria-invalid={taken || name.error !== undefined || undefined}
            disabled={off}
            spellCheck={false}
            maxLength={MAX_ID}
            dir="ltr"
            className="font-mono"
            onChange={(event) => {
              const next = event.target.value;
              setIdText(next);
              if (next !== column.id && !columnOf(graph, next)) onChange(updateColumn(graph, column.id, { id: next }), { kind: 'column', id: next });
            }}
            onBlur={() => setIdText(column.id)}
          />
        </Field>
      </Fold>
      {editable && (
        <div className="work-flow-actions">
          <Button variant="secondary" size="sm" onClick={() => onMove(column.id, -1)} disabled={at <= 0}>
            {t('earlier')}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => onMove(column.id, 1)} disabled={at >= graph.columns.length - 1}>
            {t('later')}
          </Button>
          <Button
            variant="destructive-ghost"
            size="sm"
            className="ms-auto"
            onClick={() => onRemove({ kind: 'column', id: column.id })}
            aria-label={t('removeStage', { name: column.label || column.id })}
          >
            {t('remove')}
          </Button>
        </div>
      )}
    </>
  );
}

/** "Claude Code · sonnet · high": the agent's profile, then the model and the effort chosen for it. */
function recipeWords(recipe: Recipe, profiles: RecipeOption[], providers: Record<string, string>): string {
  const id = profileOfRecipe(recipe.provider, profiles, providers);
  return [profiles.find((profile) => profile.id === id)?.name ?? id, recipe.model, recipe.effort].filter(Boolean).join(' · ');
}

function AgentSettings({
  graph,
  profiles,
  providers,
  editable,
  column,
  agent,
  index,
  refusal,
  onChange,
  onRemove,
}: WorkflowPanelProps & { column: WorkflowColumn; agent: WorkflowAgent; index: number }) {
  const tCommon = useTranslations('common');
  const t = useTranslations('work.panel');
  const id = useId();
  const off = !editable;
  const set = (changes: Partial<WorkflowAgent>) => onChange(updateAgent(graph, column.id, index, changes));
  const name = useInternalName(refusal, { kind: 'agent', column: column.id, index }, agent.id);
  const role = ROLES.find((r) => r.role === agent.role);
  const start = STARTS.find((s) => s.start === agent.start);
  return (
    <>
      <Field label={tCommon('name')} htmlFor={`${id}-label`}>
        <Input id={`${id}-label`} value={agent.label} maxLength={MAX_LABEL} disabled={off} onChange={(e) => set({ label: e.target.value })} />
      </Field>
      <Field label={t('whatItDoes')} htmlFor={`${id}-role`} hint={role && translate(role.detail)}>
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
      <RecipeFields recipe={agent.recipe} profiles={profiles} providers={providers} disabled={off} onChange={(recipe) => set({ recipe })} />
      <Fold summary={t('internalNameIs', { id: agent.id })} className="work-flow-internal" open={name.open} onOpenChange={name.setOpen}>
        <Field label={t('internalName')} htmlFor={`${id}-id`} hint={t('agentIdHint')} error={name.error} className="[&>label]:sr-only">
          <Input
            id={`${id}-id`}
            value={agent.id}
            aria-invalid={name.error !== undefined || undefined}
            maxLength={MAX_ID}
            spellCheck={false}
            disabled={off}
            dir="ltr"
            className="font-mono"
            onChange={(e) => set({ id: e.target.value })}
          />
        </Field>
      </Fold>
      {editable && (
        <div className="work-flow-actions">
          <Button variant="destructive-ghost" size="sm" className="ms-auto" onClick={() => onRemove({ kind: 'agent', column: column.id, index })}>
            {t('removeAgent')}
          </Button>
        </div>
      )}
    </>
  );
}

/**
 * The agent profile that the agent starts, a model of it that the workspace offers, its effort
 * when the profile's program takes one, and the instructions. A new profile goes back to its own
 * model and effort. A profile or a model that the caller may not choose stays as it is saved,
 * marked: the API refuses it only when it is chosen again. A recipe that names an agent provider
 * (`claude`) shows the profile that the engine's map gives it, and keeps its provider until
 * another profile is chosen.
 */
function RecipeFields({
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
    <>
      <Field label={t('profile')} htmlFor={`${id}-profile`} hint={option ? undefined : t('profileNotYours')}>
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
      <div className="work-flow-pair">
        <Field label={t('model')} htmlFor={`${id}-model`} hint={option && !models.length ? t('modelNotOffered') : undefined}>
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
              <option value="">{t('profileDefault')}</option>
              {recipe.effort && !efforts.includes(recipe.effort) && <option value={recipe.effort}>{recipe.effort}</option>}
              {efforts.map((effort) => (
                <option key={effort} value={effort}>
                  {effort}
                </option>
              ))}
            </Select>
          </Field>
        )}
      </div>
      <Field label={t('instructions')} htmlFor={`${id}-prompt`} hint={t('instructionsHint')}>
        <Textarea
          id={`${id}-prompt`}
          value={recipe.prompt}
          maxLength={MAX_PROMPT}
          disabled={disabled}
          className="min-h-32"
          onChange={(e) => onChange({ ...recipe, prompt: e.target.value })}
        />
      </Field>
    </>
  );
}

function LinkSettings({ graph, editable, edge, onChange, onRemove }: WorkflowPanelProps & { edge: WorkflowEdge }) {
  const t = useTranslations('work.panel');
  const id = useId();
  const off = !editable;
  const backward = isBackward(graph, edge);
  const set = (changes: Partial<Omit<WorkflowEdge, 'from' | 'to'>>) => onChange(updateEdge(graph, edge.from, edge.to, changes));
  // The link that lost its approval by its new target, so that the sheet says it.
  const [lost, setLost] = useState<{ from: string; to: string } | null>(null);
  const targets = graph.columns.filter((column) => column.id === edge.to || (column.id !== edge.from && !edgeOf(graph, edge.from, column.id)));
  const goTo = (to: string) => {
    const next = retarget(graph, edge.from, edge.to, to);
    if (typeof next === 'string') return;
    setLost(next.lost ? { from: edge.from, to } : null);
    onChange(next.graph, { kind: 'edge', from: edge.from, to });
  };
  return (
    <>
      <Field label={t('from')} htmlFor={`${id}-from`}>
        <Input id={`${id}-from`} value={labelOf(graph, edge.from)} readOnly disabled={off} />
      </Field>
      <Field label={t('to')} htmlFor={`${id}-to`}>
        <Select id={`${id}-to`} value={edge.to} disabled={off} onChange={(event) => goTo(event.target.value)}>
          {targets.map((column) => (
            <option key={column.id} value={column.id}>
              {column.label || column.id}
            </option>
          ))}
        </Select>
      </Field>
      {lost && lost.from === edge.from && lost.to === edge.to && !edge.approves && <Notice>{t('approvesLost')}</Notice>}
      <div className="work-flow-section">
        <Option label={t('onlyYou')} detail={t('onlyYouHint')} checked={edge.by === 'you'} disabled={off} onChange={(on) => set({ by: on ? 'you' : 'agents' })} />
        <Option label={t('needsNote')} detail={t('needsNoteHint')} checked={edge.note} disabled={off} onChange={(note) => set({ note })} />
        <Option
          label={t('approves')}
          detail={t('approvesHint')}
          checked={edge.approves}
          disabled={off || (backward && !edge.approves)}
          reason={backward ? t('approvesForwardOnly') : undefined}
          onChange={(approves) => set({ approves })}
        />
      </div>
      <Field
        label={t('limit')}
        htmlFor={`${id}-limit`}
        hint={t('limitHint')}
        error={edge.limit === null || isLimit(edge.limit) ? undefined : translate(LIMIT_HINT)}
      >
        <NumberInput id={`${id}-limit`} value={edge.limit} none={t('limitNone')} disabled={off} onChange={(limit) => set({ limit })} />
      </Field>
      {editable && (
        <div className="work-flow-actions">
          <Button variant="destructive-ghost" size="sm" className="ms-auto" onClick={() => onRemove({ kind: 'edge', from: edge.from, to: edge.to })}>
            {t('removeLink')}
          </Button>
        </div>
      )}
    </>
  );
}
