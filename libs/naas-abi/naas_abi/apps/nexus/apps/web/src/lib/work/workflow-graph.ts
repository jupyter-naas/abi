/**
 * The workflow editor's model: a workflow's definition as a graph (its columns from left to
 * right, the edges between them) and the edits the editor makes on it. Each function is pure:
 * it takes the draft and gives a new one, or the reason why it cannot (a string).
 *
 * The draft keeps the wire's names (`WorkflowDefinition`, snake_case): a save sends it as it
 * is. The API checks every rule; the editor only keeps a draft that it can show (two columns
 * never share an id, an edge always joins two columns).
 */
import { msg, translate, type Message } from '@/i18n/message';
import type {
  AgentRole,
  AgentStart,
  Recipe,
  Workflow,
  WorkflowAgent,
  WorkflowColumn,
  WorkflowDefinition,
  WorkflowEdge,
} from './types';

/** A workflow's definition with each setting given. */
export interface WorkflowGraph {
  name: string;
  columns: WorkflowColumn[];
  edges: WorkflowEdge[];
  send_back_limit: number;
  subtasks: number | null;
  go: string | null;
  final_review: string | null;
  start: string | null;
  default: boolean;
}

/** What the editor may build, as the API says (`GET .../workflow-options`). */
export interface WorkflowLimits {
  columns: number;
  agents_per_column: number;
}

/** What the panel edits: the workflow's settings, a column, one of its agents, or an edge. */
export type GraphSelection =
  | { kind: 'workflow' }
  | { kind: 'column'; id: string }
  | { kind: 'agent'; column: string; index: number }
  | { kind: 'edge'; from: string; to: string };

export const WORKFLOW: GraphSelection = { kind: 'workflow' };

export const DEFAULT_SEND_BACK_LIMIT = 5;
export const DEFAULT_LANDING_REFUSAL_LIMIT = 3;
export const MAX_NAME = 60;
export const MAX_LABEL = 40;
export const MAX_ID = 32;
export const MAX_LIMIT = 20;
export const MAX_PROMPT = 10_000;

export const ROLES: { role: AgentRole; label: Message; detail: Message }[] = [
  { role: 'plans', label: msg('work.graph.roles.plans.label'), detail: msg('work.graph.roles.plans.detail') },
  { role: 'builds', label: msg('work.graph.roles.builds.label'), detail: msg('work.graph.roles.builds.detail') },
  { role: 'reviews', label: msg('work.graph.roles.reviews.label'), detail: msg('work.graph.roles.reviews.detail') },
  { role: 'helps', label: msg('work.graph.roles.helps.label'), detail: msg('work.graph.roles.helps.detail') },
  { role: 'lands', label: msg('work.graph.roles.lands.label'), detail: msg('work.graph.roles.lands.detail') },
];

export const STARTS: { start: AgentStart; label: Message; detail: Message }[] = [
  { start: 'on_entry', label: msg('work.graph.starts.on_entry.label'), detail: msg('work.graph.starts.on_entry.detail') },
  { start: 'by_hand', label: msg('work.graph.starts.by_hand.label'), detail: msg('work.graph.starts.by_hand.detail') },
  { start: 'on_landing_refusal', label: msg('work.graph.starts.on_landing_refusal.label'), detail: msg('work.graph.starts.on_landing_refusal.detail') },
];

/**
 * The profile a recipe's `provider` names: a profile of `profiles` by its id, else the one the
 * engine's map gives the agent provider (`claude`, as Standard was seeded before recipes named
 * profiles), else the provider as it is.
 */
export function profileOfRecipe(
  provider: string,
  profiles: readonly { id: string }[],
  providers: Readonly<Record<string, string>> = {},
): string {
  if (profiles.some((p) => p.id === provider)) return provider;
  return Object.prototype.hasOwnProperty.call(providers, provider) ? providers[provider] : provider;
}

/** The draft of a workflow as read. */
export function graphOf(workflow: Workflow): WorkflowGraph {
  const d = workflow.definition;
  return {
    name: d.name ?? workflow.name,
    columns: (d.columns ?? []).map((column) => ({
      ...column,
      agents: (column.agents ?? []).map((agent) => ({ ...agent, recipe: { ...agent.recipe } })),
      landing_refusal_limit: column.landing_refusal_limit ?? DEFAULT_LANDING_REFUSAL_LIMIT,
    })),
    edges: (d.edges ?? []).map((edge) => ({ ...edge, limit: edge.limit ?? null })),
    send_back_limit: d.send_back_limit ?? DEFAULT_SEND_BACK_LIMIT,
    subtasks: d.subtasks ?? null,
    go: d.go ?? null,
    final_review: d.final_review ?? null,
    start: d.start ?? null,
    default: d.default ?? workflow.default,
  };
}

/** A limit as the API takes it: a whole number from 1 to MAX_LIMIT. */
export function isLimit(value: number | null): boolean {
  return value !== null && Number.isInteger(value) && value >= 1 && value <= MAX_LIMIT;
}

export const LIMIT_HINT = msg('work.graph.limitHint', { max: MAX_LIMIT });

/**
 * The first number field of the draft that is not a limit (a field cleared while typing is
 * NaN), with where it is and what to do: a save waits until there is none. A column that does
 * not land shows no landing refusal limit: its value is not checked, and a save sends the default.
 */
export function numberProblem(graph: WorkflowGraph): { at: GraphSelection; message: string } | null {
  if (!isLimit(graph.send_back_limit)) {
    return { at: WORKFLOW, message: translate(msg('work.graph.sendBackNotNumber', { hint: translate(LIMIT_HINT) })) };
  }
  const column = graph.columns.find((c) => c.lands && !isLimit(c.landing_refusal_limit));
  if (column) {
    return {
      at: { kind: 'column', id: column.id },
      message: translate(msg('work.graph.refusalNotNumber', { name: column.label || column.id, hint: translate(LIMIT_HINT) })),
    };
  }
  const edge = graph.edges.find((e) => e.limit !== null && !isLimit(e.limit));
  if (edge) {
    return {
      at: { kind: 'edge', from: edge.from, to: edge.to },
      message: translate(msg('work.graph.edgeNotNumber', { name: edgeName(graph, edge), hint: translate(LIMIT_HINT) })),
    };
  }
  return null;
}

/** The definition a save sends: the draft, its name and labels trimmed. The API keeps the owner. */
export function definitionOf(graph: WorkflowGraph, id: number): WorkflowDefinition {
  return {
    id,
    ...graph,
    name: graph.name.trim(),
    columns: graph.columns.map((column) => ({
      ...column,
      landing_refusal_limit:
        column.lands || isLimit(column.landing_refusal_limit) ? column.landing_refusal_limit : DEFAULT_LANDING_REFUSAL_LIMIT,
      label: column.label.trim(),
      agents: column.agents.map((agent) => ({ ...agent, label: agent.label.trim() })),
    })),
  };
}

export function sameGraph(a: WorkflowGraph, b: WorkflowGraph): boolean {
  return JSON.stringify(definitionOf(a, 0)) === JSON.stringify(definitionOf(b, 0));
}

export function columnOf(graph: WorkflowGraph, id: string | null | undefined): WorkflowColumn | undefined {
  return id == null ? undefined : graph.columns.find((column) => column.id === id);
}

export function columnIndex(graph: WorkflowGraph, id: string): number {
  return graph.columns.findIndex((column) => column.id === id);
}

export function labelOf(graph: WorkflowGraph, id: string): string {
  return columnOf(graph, id)?.label || id;
}

export function edgeOf(graph: WorkflowGraph, from: string, to: string): WorkflowEdge | undefined {
  return graph.edges.find((edge) => edge.from === from && edge.to === to);
}

/** An edge goes backward when its target sits left of its source. */
export function isBackward(graph: WorkflowGraph, edge: Pick<WorkflowEdge, 'from' | 'to'>): boolean {
  return columnIndex(graph, edge.to) < columnIndex(graph, edge.from);
}

export function edgeName(graph: WorkflowGraph, edge: Pick<WorkflowEdge, 'from' | 'to'>): string {
  return `${labelOf(graph, edge.from)} → ${labelOf(graph, edge.to)}`;
}

/** What an edge asks, in short, for its label on the canvas. */
export function edgeFlags(edge: WorkflowEdge): string[] {
  return [
    edge.by === 'you' ? translate(msg('work.graph.flags.byYou')) : '',
    edge.approves ? translate(msg('work.graph.flags.approves')) : '',
    edge.note ? translate(msg('work.graph.flags.note')) : '',
    edge.limit !== null ? translate(msg('work.graph.flags.limit', { limit: edge.limit })) : '',
  ].filter(Boolean);
}

/** What a column is, in short, for its card. */
export function columnMarks(graph: WorkflowGraph, column: WorkflowColumn): string[] {
  return [
    column.incoming ? translate(msg('work.graph.marks.incoming')) : '',
    column.lands ? translate(msg('work.graph.marks.lands')) : '',
    column.pull_request ? translate(msg('work.graph.marks.pullRequest')) : '',
    column.final ? translate(msg('work.graph.marks.final')) : '',
    column.split ? translate(msg('work.graph.marks.splits')) : '',
    graph.go === column.id ? translate(msg('work.graph.marks.go')) : '',
    graph.final_review === column.id ? translate(msg('work.graph.marks.finalReview')) : '',
    graph.start === column.id ? translate(msg('work.graph.marks.start')) : '',
  ].filter(Boolean);
}

/** A column or agent id made from a label: lower case words joined by `_`, starting with a letter. */
export function slugFor(label: string): string {
  const words = label
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
  if (!words) return 'column';
  const slug = /^[a-z]/.test(words) ? words : `c_${words}`;
  return slug.slice(0, MAX_ID).replace(/_+$/, '') || 'column';
}

/** `base`, or `base_2`, `base_3`…: one that is not taken. */
export function freeId(base: string, taken: Set<string>): string {
  if (!taken.has(base)) return base;
  for (let n = 2; ; n++) {
    const suffix = `_${n}`;
    const id = `${base.slice(0, MAX_ID - suffix.length)}${suffix}`;
    if (!taken.has(id)) return id;
  }
}

function freeLabel(base: string, taken: Set<string>): string {
  if (!taken.has(base.toLowerCase())) return base;
  for (let n = 2; ; n++) if (!taken.has(`${base} ${n}`.toLowerCase())) return `${base} ${n}`;
}

const agentIds = (graph: WorkflowGraph) =>
  new Set(graph.columns.flatMap((column) => column.agents.map((agent) => agent.id)));

/**
 * A column without agents after `after`, or else before the first final column. Why not, when
 * the workflow has as many columns as it may.
 */
export function addColumn(
  graph: WorkflowGraph,
  limits: WorkflowLimits,
  after?: string | null,
): { graph: WorkflowGraph; id: string } | string {
  if (graph.columns.length >= limits.columns) return translate(msg('work.graph.tooManyColumns', { count: limits.columns }));
  const label = freeLabel(translate(msg('work.graph.newColumn')), new Set(graph.columns.map((column) => column.label.toLowerCase())));
  const id = freeId(slugFor(label), new Set(graph.columns.map((column) => column.id)));
  const column: WorkflowColumn = {
    id,
    label,
    agents: [],
    lands: false,
    final: false,
    split: false,
    landing_refusal_limit: DEFAULT_LANDING_REFUSAL_LIMIT,
    pull_request: false,
    incoming: false,
  };
  const anchor = after ? columnIndex(graph, after) + 1 : 0;
  const firstFinal = graph.columns.findIndex((c) => c.final);
  const at = anchor > 0 ? anchor : firstFinal >= 0 ? firstFinal : graph.columns.length;
  return { graph: { ...graph, columns: [...graph.columns.slice(0, at), column, ...graph.columns.slice(at)] }, id };
}

/** The column moved `by` places left (negative) or right, kept within the ends. */
export function moveColumn(graph: WorkflowGraph, id: string, by: number): WorkflowGraph {
  const from = columnIndex(graph, id);
  const to = Math.max(0, Math.min(graph.columns.length - 1, from + by));
  if (from < 0 || from === to) return graph;
  const columns = [...graph.columns];
  const [moved] = columns.splice(from, 1);
  columns.splice(to, 0, moved);
  return { ...graph, columns };
}

/** The workflow without the column, its edges and the settings that name it; why not, for the last column. */
export function removeColumn(graph: WorkflowGraph, id: string): WorkflowGraph | string {
  if (!columnOf(graph, id)) return graph;
  if (graph.columns.length <= 1) return translate(msg('work.graph.oneColumn'));
  const unset = (value: string | null) => (value === id ? null : value);
  return {
    ...graph,
    columns: graph.columns.filter((column) => column.id !== id),
    edges: graph.edges.filter((edge) => edge.from !== id && edge.to !== id),
    go: unset(graph.go),
    final_review: unset(graph.final_review),
    start: unset(graph.start),
  };
}

/** A change of a column. A new id (only before it is saved) carries its edges and the settings that name it. */
export function updateColumn(graph: WorkflowGraph, id: string, changes: Partial<WorkflowColumn>): WorkflowGraph {
  const renamed = changes.id !== undefined && changes.id !== id ? changes.id : null;
  const swap = (value: string) => (renamed && value === id ? renamed : value);
  const swapOrNull = (value: string | null) => (value === null ? null : swap(value));
  return {
    ...graph,
    columns: graph.columns.map((column) => (column.id === id ? { ...column, ...changes } : column)),
    edges: renamed ? graph.edges.map((edge) => ({ ...edge, from: swap(edge.from), to: swap(edge.to) })) : graph.edges,
    go: swapOrNull(graph.go),
    final_review: swapOrNull(graph.final_review),
    start: swapOrNull(graph.start),
  };
}

/**
 * A new label. While the column is not saved and its id came from its label, the id follows
 * the label. Gives the column's id after the change.
 */
export function relabelColumn(
  graph: WorkflowGraph,
  id: string,
  label: string,
  saved: WorkflowGraph | null,
): { graph: WorkflowGraph; id: string } {
  const column = columnOf(graph, id);
  if (!column) return { graph, id };
  const taken = new Set(graph.columns.filter((c) => c.id !== id).map((c) => c.id));
  const fixed = Boolean(saved && columnOf(saved, id));
  const follows = !fixed && (!column.label.trim() || id === freeId(slugFor(column.label), taken));
  const next = follows && label.trim() ? freeId(slugFor(label), taken) : id;
  return { graph: updateColumn(graph, id, { label, id: next }), id: next };
}

/** Whether the column's id is fixed: the saved workflow has it. */
export function isFixedId(saved: WorkflowGraph | null, id: string): boolean {
  return Boolean(saved && columnOf(saved, id));
}

/** The columns an edge from `from` can still go to. */
export function edgeTargets(graph: WorkflowGraph, from: string): WorkflowColumn[] {
  return graph.columns.filter((column) => column.id !== from && !edgeOf(graph, from, column.id));
}

/** A new edge that agents take, with no condition; why not, when it cannot be added. */
export function connect(graph: WorkflowGraph, from: string, to: string): WorkflowGraph | string {
  if (!columnOf(graph, from) || !columnOf(graph, to)) return translate(msg('work.graph.edgeJoins'));
  if (from === to) return translate(msg('work.graph.edgeSelf', { name: labelOf(graph, from) }));
  if (edgeOf(graph, from, to)) return translate(msg('work.graph.edgeThere', { name: edgeName(graph, { from, to }) }));
  return { ...graph, edges: [...graph.edges, { from, to, by: 'agents', note: false, approves: false, limit: null }] };
}

export function updateEdge(
  graph: WorkflowGraph,
  from: string,
  to: string,
  changes: Partial<Omit<WorkflowEdge, 'from' | 'to'>>,
): WorkflowGraph {
  return {
    ...graph,
    edges: graph.edges.map((edge) => (edge.from === from && edge.to === to ? { ...edge, ...changes } : edge)),
  };
}

/**
 * The link from `from` to `to` goes to `target` now, with its conditions, at its place in the list.
 * Only a link that goes on approves: one that goes back now loses it (`lost`). Why not, when it
 * cannot go there.
 */
export function retarget(graph: WorkflowGraph, from: string, to: string, target: string): { graph: WorkflowGraph; lost: boolean } | string {
  const edge = edgeOf(graph, from, to);
  if (!edge || target === to) return { graph, lost: false };
  const check = connect(graph, from, target);
  if (typeof check === 'string') return check;
  const lost = edge.approves && isBackward(graph, { from, to: target });
  return {
    graph: { ...graph, edges: graph.edges.map((other) => (other === edge ? { ...edge, to: target, approves: edge.approves && !lost } : other)) },
    lost,
  };
}

export function removeEdge(graph: WorkflowGraph, from: string, to: string): WorkflowGraph {
  return { ...graph, edges: graph.edges.filter((edge) => !(edge.from === from && edge.to === to)) };
}

/**
 * A new agent in the column, named after it: one that lands in the column that lands, a
 * reviewer elsewhere, on the `recipe` given. Why not, when the column has as many agents as it may.
 */
export function addAgent(
  graph: WorkflowGraph,
  columnId: string,
  limits: WorkflowLimits,
  recipe: Recipe,
): WorkflowGraph | string {
  const column = columnOf(graph, columnId);
  if (!column) return graph;
  if (column.agents.length >= limits.agents_per_column) {
    return translate(msg('work.graph.tooManyAgents', { count: limits.agents_per_column }));
  }
  const lands = column.lands && !column.agents.some((agent) => agent.role === 'lands');
  const agent: WorkflowAgent = {
    id: freeId(column.id, agentIds(graph)),
    label: column.agents.length ? `${column.label} ${column.agents.length + 1}` : column.label,
    role: lands ? 'lands' : 'reviews',
    start: lands ? 'on_landing_refusal' : 'on_entry',
    recipe: { ...recipe },
  };
  return updateColumn(graph, columnId, { agents: [...column.agents, agent] });
}

export function updateAgent(
  graph: WorkflowGraph,
  columnId: string,
  index: number,
  changes: Partial<WorkflowAgent>,
): WorkflowGraph {
  const column = columnOf(graph, columnId);
  if (!column) return graph;
  return updateColumn(graph, columnId, {
    agents: column.agents.map((agent, i) => (i === index ? { ...agent, ...changes } : agent)),
  });
}

export function removeAgent(graph: WorkflowGraph, columnId: string, index: number): WorkflowGraph {
  const column = columnOf(graph, columnId);
  if (!column) return graph;
  return updateColumn(graph, columnId, { agents: column.agents.filter((_, i) => i !== index) });
}

/** The selection's element without it: the draft after Delete, and what is selected after. */
export function removeSelected(
  graph: WorkflowGraph,
  selection: GraphSelection,
): { graph: WorkflowGraph; selection: GraphSelection } | string {
  if (selection.kind === 'edge') {
    return { graph: removeEdge(graph, selection.from, selection.to), selection: { kind: 'column', id: selection.from } };
  }
  if (selection.kind === 'agent') {
    return { graph: removeAgent(graph, selection.column, selection.index), selection: { kind: 'column', id: selection.column } };
  }
  if (selection.kind === 'column') {
    const next = removeColumn(graph, selection.id);
    if (typeof next === 'string') return next;
    const at = Math.min(columnIndex(graph, selection.id), next.columns.length - 1);
    const neighbour = next.columns[Math.max(0, at)];
    return { graph: next, selection: neighbour ? { kind: 'column', id: neighbour.id } : WORKFLOW };
  }
  return translate(msg('work.graph.selectToRemove'));
}

/** Whether the selection names an element that the draft has. */
export function selectionExists(graph: WorkflowGraph, selection: GraphSelection): boolean {
  if (selection.kind === 'workflow') return true;
  if (selection.kind === 'column') return Boolean(columnOf(graph, selection.id));
  if (selection.kind === 'agent') return Boolean(columnOf(graph, selection.column)?.agents[selection.index]);
  return Boolean(edgeOf(graph, selection.from, selection.to));
}

export function sameSelection(a: GraphSelection | null, b: GraphSelection | null): boolean {
  if (!a || !b || a.kind !== b.kind) return false;
  if (a.kind === 'column' && b.kind === 'column') return a.id === b.id;
  if (a.kind === 'agent' && b.kind === 'agent') return a.column === b.column && a.index === b.index;
  if (a.kind === 'edge' && b.kind === 'edge') return a.from === b.from && a.to === b.to;
  return true;
}

/** The column of a selection: the column itself, or an agent's. */
export function selectedColumn(selection: GraphSelection | null): string | null {
  if (selection?.kind === 'column') return selection.id;
  if (selection?.kind === 'agent') return selection.column;
  return null;
}

/**
 * The element that a refusal names (`element` of a 422: `workflow`, `column:<id>`,
 * `agent:<id>`, `edge:<from>:<to>`), in the draft that was sent. Null: it names none, or one
 * that the draft does not have.
 */
export function selectionOfElement(graph: WorkflowGraph, element: string | null | undefined): GraphSelection | null {
  if (!element) return null;
  if (element === 'workflow') return WORKFLOW;
  const [kind, ...rest] = element.split(':');
  if (kind === 'column' && rest.length === 1) {
    return columnOf(graph, rest[0]) ? { kind: 'column', id: rest[0] } : null;
  }
  if (kind === 'agent' && rest.length === 1) {
    for (const column of graph.columns) {
      const index = column.agents.findIndex((agent) => agent.id === rest[0]);
      if (index >= 0) return { kind: 'agent', column: column.id, index };
    }
    return null;
  }
  if (kind === 'edge' && rest.length === 2) {
    return edgeOf(graph, rest[0], rest[1]) ? { kind: 'edge', from: rest[0], to: rest[1] } : null;
  }
  return null;
}

/** Whether `flagged` (a refused element) marks the column `id` on the canvas: the column or one of its agents. */
export function flagsColumn(flagged: GraphSelection | null, id: string): boolean {
  return selectedColumn(flagged) === id;
}

// -- the keys: what an arrow selects ----------------------------------------------------

/** The edges of a column, as the arrows go through them: those that leave it, left to right by target. */
export function edgesFrom(graph: WorkflowGraph, id: string): WorkflowEdge[] {
  return graph.edges
    .filter((edge) => edge.from === id)
    .sort((a, b) => columnIndex(graph, a.to) - columnIndex(graph, b.to));
}

export type Arrow = 'ArrowLeft' | 'ArrowRight' | 'ArrowUp' | 'ArrowDown';

/**
 * What an arrow selects from `selection`:
 * - ← / →: the column before or after (from an edge or an agent, the one before or after its column);
 * - ↓: the next edge that leaves the column (from the column, its first edge);
 * - ↑: the edge before (from its first edge, the column).
 * With nothing selected (the workflow), an arrow selects the first column.
 */
export function arrowSelection(graph: WorkflowGraph, selection: GraphSelection, arrow: Arrow): GraphSelection {
  if (!graph.columns.length) return WORKFLOW;
  const anchor = selection.kind === 'edge' ? selection.from : selectedColumn(selection);
  const at = anchor === null ? -1 : columnIndex(graph, anchor);
  if (at < 0) return { kind: 'column', id: graph.columns[0].id };
  if (arrow === 'ArrowLeft' || arrow === 'ArrowRight') {
    const next = Math.max(0, Math.min(graph.columns.length - 1, at + (arrow === 'ArrowLeft' ? -1 : 1)));
    return { kind: 'column', id: graph.columns[next].id };
  }
  const edges = edgesFrom(graph, anchor!);
  const current = selection.kind === 'edge' ? edges.findIndex((e) => e.to === selection.to) : -1;
  const next = current + (arrow === 'ArrowDown' ? 1 : -1);
  if (next < 0) return { kind: 'column', id: anchor! };
  const edge = edges[Math.min(next, edges.length - 1)];
  return edge ? { kind: 'edge', from: edge.from, to: edge.to } : { kind: 'column', id: anchor! };
}
