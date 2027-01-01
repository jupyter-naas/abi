/**
 * What a stage of a workflow does, and when its links take a task on, in words: the sentences of
 * the editor's list of stages, of its graph and of its side sheet. Pure: it reads the draft.
 *
 * Each sentence is one text of the catalog with the name as a value, so a language may put the
 * name where it likes. Only what is on is said, in the order that a task meets it.
 */
import { formatter } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
import type { AgentRole, WorkflowAgent, WorkflowColumn, WorkflowEdge } from './types';
import { isBackward, isLimit, labelOf, type WorkflowGraph } from './workflow-graph';

/** From this many agents on, a stage names them in one sentence. */
const MANY_AGENTS = 3;

const nameOf = (agent: WorkflowAgent) => agent.label.trim() || agent.id;

const ON_ENTRY: Record<AgentRole, (name: string) => Message> = {
  plans: (name) => msg('work.words.plans', { name }),
  builds: (name) => msg('work.words.builds', { name }),
  reviews: (name) => msg('work.words.reviews', { name }),
  helps: (name) => msg('work.words.helps', { name }),
  lands: (name) => msg('work.words.landsAgain', { name }),
};

/** "The Scoping agent plans the task." */
function agentSentence(agent: WorkflowAgent): string {
  const name = nameOf(agent);
  if (agent.start === 'by_hand') return translate(msg('work.words.byHand', { name }));
  if (agent.start === 'on_landing_refusal') return translate(msg('work.words.onRefusal', { name }));
  return translate((ON_ENTRY[agent.role] ?? ON_ENTRY.reviews)(name));
}

function whoWorks(column: WorkflowColumn): string[] {
  if (column.agents.length >= MANY_AGENTS) {
    return [translate(msg('work.words.many', { count: column.agents.length, names: formatter().list(column.agents.map(nameOf)) }))];
  }
  if (column.agents.length > 0) return column.agents.map(agentSentence);
  if (column.incoming) return [translate(msg('work.words.incoming'))];
  return column.final ? [] : [translate(msg('work.words.waits'))];
}

/** The sentences of a stage: who works there, then what happens there. */
export function stageSentences(graph: WorkflowGraph, column: WorkflowColumn): string[] {
  const said = (on: boolean, message: Message) => (on ? [translate(message)] : []);
  return [
    ...whoWorks(column),
    ...said(column.pull_request, msg('work.words.pullRequest')),
    ...said(column.lands, msg('work.words.lands')),
    ...said(column.split, msg('work.words.split')),
    ...said(graph.go === column.id, msg('work.words.go')),
    ...said(graph.final_review === column.id, msg('work.words.finalReview')),
    ...said(graph.start === column.id, msg('work.words.start')),
    ...said(column.final, msg('work.words.final')),
  ];
}

/** The conditions of a link, as the values of its sentence. */
type Conditions = Pick<WorkflowEdge, 'by' | 'approves' | 'note' | 'limit'>;

const values = ({ by, approves, note, limit }: Conditions) => ({
  you: String(by === 'you'),
  approves: String(approves),
  note: String(note),
  // A number that is not one yet (the field is cleared while typing) says no limit.
  limit: isLimit(limit) ? limit! : 0,
});

/** "To Security, approves", "Back to In progress, with a note, at most 3 times". */
export function linkWords(graph: WorkflowGraph, edge: WorkflowEdge): string {
  return translate(msg('work.words.link', { name: labelOf(graph, edge.to), backward: String(isBackward(graph, edge)), ...values(edge) }));
}

/** The same link, seen from the stage it goes to: "From QA, with a note". */
export function arrivalWords(graph: WorkflowGraph, edge: WorkflowEdge): string {
  return translate(msg('work.words.arrival', { name: labelOf(graph, edge.from), ...values(edge) }));
}

/** What is true of each of the links (they go to one stage), as one link's words. */
export function sharedLinkWords(graph: WorkflowGraph, edges: readonly WorkflowEdge[]): string {
  const [first] = edges;
  return linkWords(graph, {
    ...first,
    by: edges.every((edge) => edge.by === 'you') ? 'you' : 'agents',
    approves: edges.every((edge) => edge.approves),
    note: edges.every((edge) => edge.note),
    limit: edges.every((edge) => edge.limit === first.limit) ? first.limit : null,
  });
}

/** Who works in the stage, in two or three words for the graph: "Build agent", "3 agents", "Waits for you". */
export function whoShort(column: WorkflowColumn): string {
  if (column.agents.length === 1) return translate(msg('work.words.oneAgent', { name: nameOf(column.agents[0]) }));
  if (column.agents.length > 1) return translate(msg('work.canvas.agentCount', { count: column.agents.length }));
  return column.final ? '' : translate(msg('work.canvas.waitsForYou'));
}
