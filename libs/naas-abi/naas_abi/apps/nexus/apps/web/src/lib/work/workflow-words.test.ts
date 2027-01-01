// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import type { AgentRole, AgentStart, WorkflowAgent, WorkflowColumn, WorkflowDefinition, WorkflowEdge } from './types';
import { columnOf, definitionOf, graphOf, type WorkflowGraph } from './workflow-graph';
import { arrivalWords, linkWords, sharedLinkWords, stageSentences, whoShort } from './workflow-words';
import { FAKE_STANDARD, FAKE_STANDARD_SUBTASKS, fakeWorkflow } from './work.testkit';

registerTestCatalog();
afterEach(() => registerTestCatalog());

const agent = (label: string, role: AgentRole = 'builds', start: AgentStart = 'on_entry'): WorkflowAgent => ({
  id: label.toLowerCase() || 'nameless',
  label,
  role,
  start,
  recipe: { provider: 'claude-code', model: null, effort: null, prompt: '' },
});
const stage = (extra: Partial<WorkflowColumn> = {}): WorkflowColumn => ({
  id: 's', label: 'Stage', agents: [], lands: false, final: false, split: false, landing_refusal_limit: 3, pull_request: false, incoming: false, ...extra,
});
const graphWith = (columns: WorkflowColumn[], extra: Partial<WorkflowGraph> = {}): WorkflowGraph => ({
  name: 'W', columns, edges: [], send_back_limit: 5, subtasks: null, go: null, final_review: null, start: null, default: false, ...extra,
});
const say = (column: WorkflowColumn, extra: Partial<WorkflowGraph> = {}) => stageSentences(graphWith([column], extra), column);

describe('what a stage says', () => {
  it('who waits there when it has no agent', () => {
    expect(say(stage({ incoming: true }))).toEqual(['New tasks wait here for you.']);
    expect(say(stage())).toEqual(['The task waits for you.']);
    expect(say(stage({ final: true }))).toEqual(['The task can be archived.']);
  });

  it('what each agent does, and when it starts', () => {
    const said = (role: AgentRole, start?: AgentStart) => say(stage({ agents: [agent('Ada', role, start)] }))[0];
    expect(said('plans')).toBe('The Ada agent plans the task.');
    expect(said('builds')).toBe('The Ada agent works on the branch.');
    expect(said('reviews')).toBe('The Ada agent reads the changes.');
    expect(said('helps')).toBe('The Ada agent works with you.');
    expect(said('reviews', 'by_hand')).toBe('You start the Ada agent.');
    expect(said('lands', 'on_landing_refusal')).toBe('When the landing fails, the Ada agent tries again.');
  });

  it('names three agents or more in one sentence, and an agent with no name by its id', () => {
    expect(say(stage({ agents: [agent('Review'), agent('Security')] }))).toHaveLength(2);
    expect(say(stage({ agents: [agent('Review'), agent('Security'), agent('Docs')] }))).toEqual(['3 agents work here: Review, Security, and Docs.']);
    expect(say(stage({ agents: [{ ...agent(''), id: 'build' }] }))[0]).toBe('The build agent works on the branch.');
  });

  it('only what is on, in the order that a task meets it', () => {
    const all = stage({ agents: [agent('Build')], pull_request: true, lands: true, split: true, final: true });
    expect(say(all, { go: 's', final_review: 's', start: 's' })).toEqual([
      'The Build agent works on the branch.',
      'The pull request opens.',
      'The work lands.',
      'The task can be split.',
      'Subtasks start.',
      'A split task comes here when all its subtasks landed.',
      'Subtasks begin here.',
      'The task can be archived.',
    ]);
    expect(say(all, { go: 'other' })).not.toContain('Subtasks start.');
  });

  it('reads the Standard workflow as a person would say it', () => {
    const graph = graphOf(fakeWorkflow({ definition: FAKE_STANDARD }));
    expect(graph.columns.map((column) => stageSentences(graph, column).join(' '))).toEqual([
      'New tasks wait here for you.',
      'The Scoping agent plans the task. The task can be split.',
      'The task waits for you.',
      'The Build agent works on the branch. Subtasks start.',
      'The Review agent reads the changes. A split task comes here when all its subtasks landed.',
      'The Security agent reads the changes.',
      'The QA helper agent works with you. The pull request opens.',
      'When the landing fails, the Landing agent tries again. The work lands. The task can be archived.',
    ]);
  });

  it('is in the language of the page', () => {
    registerTestCatalog('fr');
    expect(say(stage({ agents: [agent('Build')] }))).toEqual(['L’agent Build travaille sur la branche.']);
  });
});

describe('what a link says', () => {
  const graph = graphWith([stage({ id: 'a', label: 'Build' }), stage({ id: 'b', label: 'Review' }), stage({ id: 'c', label: 'Done' })]);
  const edge = (from: string, to: string, extra: Partial<WorkflowEdge> = {}): WorkflowEdge => ({ from, to, by: 'agents', note: false, approves: false, limit: null, ...extra });

  it('where it goes, and its conditions', () => {
    expect(linkWords(graph, edge('a', 'b'))).toBe('To Review');
    expect(linkWords(graph, edge('b', 'c', { approves: true }))).toBe('To Done, approves');
    expect(linkWords(graph, edge('b', 'c', { by: 'you' }))).toBe('To Done, by you');
    expect(linkWords(graph, edge('b', 'a', { note: true, limit: 3 }))).toBe('Back to Build, with a note, at most 3 times');
    expect(linkWords(graph, edge('b', 'a', { limit: 1 }))).toBe('Back to Build, at most 1 time');
    expect(linkWords(graph, edge('b', 'a', { limit: Number.NaN }))).toBe('Back to Build');
    expect(arrivalWords(graph, edge('b', 'a', { note: true }))).toBe('From Review, with a note');
  });

  it('of links together, only what is true of each', () => {
    const noted = edge('b', 'a', { note: true, limit: 3 });
    expect(sharedLinkWords(graph, [noted, edge('c', 'a', { note: true, limit: 2 })])).toBe('Back to Build, with a note');
    expect(sharedLinkWords(graph, [noted, edge('c', 'a', { limit: 3 })])).toBe('Back to Build, at most 3 times');
    expect(sharedLinkWords(graph, [edge('b', 'a', { by: 'you' }), edge('c', 'a')])).toBe('Back to Build');
  });
});

describe('the graph’s card', () => {
  it('says in short who works there', () => {
    expect(whoShort(stage({ agents: [agent('Build')] }))).toBe('Build agent');
    expect(whoShort(stage({ agents: [agent('A'), agent('B')] }))).toBe('2 agents');
    expect(whoShort(stage())).toBe('Waits for you');
    expect(whoShort(stage({ final: true }))).toBe('');
  });
});

describe('a save with no edit', () => {
  const four = { ...FAKE_STANDARD, columns: FAKE_STANDARD.columns.map((c, n) => (n === 4 ? { ...c, agents: ['A', 'B', 'C', 'D'].map((name) => agent(name, 'reviews')) } : c)) };
  const fifteen: WorkflowDefinition = {
    ...FAKE_STANDARD,
    columns: Array.from({ length: 15 }, (_, n) => stage({ id: `s${n}`, label: `Stage ${n}`, final: n === 14 })),
    edges: Array.from({ length: 14 }, (_, n) => ({ from: `s${n}`, to: `s${n + 1}`, by: 'agents', note: false, approves: n > 6, limit: null })),
    go: null, final_review: null,
  };
  it.each([['Standard', FAKE_STANDARD], ['its subtasks', FAKE_STANDARD_SUBTASKS], ['a stage with four agents', four], ['15 stages', fifteen]])(
    'sends what was read: %s',
    (_, definition) => {
      const { version: _version, owner_id: _owner, ...read } = definition;
      expect(definitionOf(graphOf(fakeWorkflow({ definition, name: definition.name!, default: definition.default! })), definition.id!)).toEqual(read);
      expect(columnOf(graphOf(fakeWorkflow({ definition })), definition.columns[0].id)).toEqual(definition.columns[0]);
    },
  );
});
