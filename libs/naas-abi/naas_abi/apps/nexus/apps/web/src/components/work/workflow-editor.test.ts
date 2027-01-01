// @vitest-environment jsdom
import { act, createElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { testText, withIntl } from '@/i18n/testing';
import { mayLeave } from '@/lib/leave-guard';
import { WorkApiError } from '@/lib/work/api';
import type { Workflow, WorkflowDefinition, WorkflowOptions } from '@/lib/work/types';
import { CONFLICT_MESSAGE } from '@/lib/work/workflow-save';
import { FAKE_STANDARD, fakeWorkflow } from '@/lib/work/work.testkit';
import type { WorkflowCanvasProps } from './workflow-canvas';
import { WorkflowEditor, type WorkflowEditorProps } from './workflow-editor';
import { WorkShortcutsProvider } from './work-shortcuts';

const push = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));
// The canvas draws with React Flow, which needs a browser's layout: what it reports is enough here.
let canvas: WorkflowCanvasProps;
vi.mock('./workflow-canvas', () => ({
  WorkflowCanvas: (props: WorkflowCanvasProps) => {
    canvas = props;
    return null;
  },
  stageCard: () => null,
}));

const COLUMN = {
  agents: [],
  lands: false,
  split: false,
  landing_refusal_limit: 3,
  pull_request: false,
  incoming: false,
};
const WORKFLOW: Workflow = {
  id: 9,
  workspace_id: 'ws',
  name: 'Flow',
  default: false,
  owner_id: 'u1',
  version: 3,
  allowed: ['UpdateWorkflow'],
  definition: {
    name: 'Flow',
    columns: [
      { ...COLUMN, id: 'build', label: 'Build', final: false },
      { ...COLUMN, id: 'done', label: 'Done', final: true },
    ],
    edges: [{ from: 'build', to: 'done', by: 'agents', note: false, approves: false, limit: null }],
  },
};
const OPTIONS: WorkflowOptions = { limits: { columns: 15, agents_per_column: 4 }, profiles: [] };

const PAGE = { view: 'stages' as const, onView: vi.fn(), listHref: '/workspace/ws/work/workflows', menu: () => [] };

let root: Root | null = null;
let host: HTMLDivElement | null = null;
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

beforeEach(() => push.mockClear());
async function render(props: WorkflowEditorProps) {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  if (!root) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
  }
  await act(async () => root!.render(withIntl(createElement(WorkShortcutsProvider, null, createElement(WorkflowEditor, props)))));
}

const button = (text: string) =>
  [...document.querySelectorAll('button')].find((b) => b.textContent?.trim().endsWith(text)) as HTMLButtonElement;
const click = async (text: string) => act(async () => button(text).click());
const rows = () => [...document.querySelectorAll<HTMLButtonElement>('[data-stage-row]')];
const row = (id: string) => rows().find((each) => each.dataset.stageRow === id)!;
const sheet = () => document.querySelector<HTMLElement>('[data-testid="workflow-panel"]');
const option = (name: string) => document.querySelector<HTMLButtonElement>(`[role="switch"][aria-label="${name}"]`)!;
const choose = async (select: HTMLElement, value: string) =>
  act(async () => {
    (select as HTMLSelectElement).value = value;
    select.dispatchEvent(new Event('change', { bubbles: true }));
  });
const press = async (key: string, init: KeyboardEventInit = {}) =>
  act(async () => {
    (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init }));
    // The focus moves in the next frame.
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
  });
const press1 = async (element: HTMLElement) =>
  act(async () => {
    element.click();
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
  });
const editor = () => document.querySelector('[data-testid="workflow-editor"]')!;
const labelled = (text: string) => {
  const label = [...document.querySelectorAll('label')].find((l) => l.textContent?.trim() === text);
  return document.getElementById(label?.htmlFor ?? '') as HTMLInputElement;
};
async function type(input: HTMLInputElement, value: string) {
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  await act(async () => {
    setValue?.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

function propsWith(updateWorkflow: (...args: never[]) => Promise<Workflow>): WorkflowEditorProps {
  return {
    api: { updateWorkflow } as unknown as WorkflowEditorProps['api'],
    workspaceId: 'ws',
    workflow: WORKFLOW,
    options: OPTIONS,
    others: [],
    editable: true,
    ...PAGE,
    onSaved: vi.fn(),
    onReload: vi.fn(),
  };
}

describe('the workflow editor', () => {
  it('saves a draft with changes on the version it started from, after a newer read, and shows the conflict', async () => {
    // The API stores version 4 (another person's save): a save of version 3 is a conflict.
    const updateWorkflow = vi.fn(async (_ws: string, _id: number, _definition: unknown, version: number) => {
      if (version !== 4) throw new WorkApiError('conflict', 409, 'Flow was saved since you read it', { version: 4 });
      return { ...WORKFLOW, version: 5 };
    });
    const onReload = vi.fn();
    const props: WorkflowEditorProps = {
      api: { updateWorkflow } as unknown as WorkflowEditorProps['api'],
      workspaceId: 'ws',
      workflow: WORKFLOW,
      options: OPTIONS,
      others: [],
      editable: true,
      ...PAGE,
      onSaved: vi.fn(),
      onReload,
    };
    await render(props);

    await click('Add stage');
    expect(editor().getAttribute('data-dirty')).toBe('true');
    // The live re-read brings the other person's save.
    const newer: Workflow = { ...WORKFLOW, name: 'Flow 2', version: 4, definition: { ...WORKFLOW.definition, name: 'Flow 2' } };
    await render({ ...props, workflow: newer });
    expect(editor().getAttribute('data-dirty')).toBe('true');
    expect(rows()).toHaveLength(3);

    await click('Save');
    expect(updateWorkflow).toHaveBeenCalledOnce();
    expect(updateWorkflow.mock.calls[0][3]).toBe(3);
    expect(editor().textContent).toContain(testText()(CONFLICT_MESSAGE));
    expect(onReload).toHaveBeenCalledOnce();
    // The draft starts again from the newest read.
    expect(editor().getAttribute('data-dirty')).toBe('false');
    expect(rows()).toHaveLength(2);
  });

  it('follows a newer read while the draft has no change, and saves on its version', async () => {
    const updateWorkflow = vi.fn(async () => ({ ...WORKFLOW, version: 5 }));
    const props: WorkflowEditorProps = {
      api: { updateWorkflow } as unknown as WorkflowEditorProps['api'],
      workspaceId: 'ws',
      workflow: WORKFLOW,
      options: OPTIONS,
      others: [],
      editable: true,
      ...PAGE,
      onSaved: vi.fn(),
      onReload: vi.fn(),
    };
    await render(props);
    await render({ ...props, workflow: { ...WORKFLOW, version: 4 } });
    await click('Add stage');
    await click('Save');
    expect((updateWorkflow.mock.calls[0] as unknown[])[3]).toBe(4);
  });

  it('does not save while a number field is not a number, and says which', async () => {
    const updateWorkflow = vi.fn(async () => ({ ...WORKFLOW, version: 4 }));
    await render(propsWith(updateWorkflow));
    await click('Settings');
    const limit = labelled('Send back, at most');

    await type(limit, '');
    expect(editor().getAttribute('data-dirty')).toBe('true');
    expect(limit.getAttribute('aria-invalid')).toBe('true');
    expect(document.querySelector('[role="alert"]')?.textContent).toBe('Type a whole number from 1 to 20.');
    // Save answers: it says which field, and goes to it.
    await press1(button('Save'));
    expect(updateWorkflow).not.toHaveBeenCalled();
    expect(document.querySelector('.work-flow-notices [role="alert"]')!.textContent).toContain('The send-back limit is not a number');
    expect(document.activeElement).toBe(limit);

    await type(limit, '4');
    expect(document.querySelector('[role="alert"]')).toBeNull();
    await click('Save');
    const sent = (updateWorkflow.mock.calls[0] as unknown[])[2] as { send_back_limit: number };
    expect(sent.send_back_limit).toBe(4);
  });

  it('takes no change while a save runs, so the saved draft is the one sent', async () => {
    let answer: (stored: Workflow) => void = () => {};
    const updateWorkflow = vi.fn(() => new Promise<Workflow>((resolve) => (answer = resolve)));
    await render(propsWith(updateWorkflow));
    await click('Add stage');
    await click('Settings');

    await click('Save');
    expect(button('Saving…').disabled).toBe(true);
    expect(button('Add stage').disabled).toBe(true);
    expect(labelled('Name').disabled).toBe(true);
    await click('Add stage');
    expect(rows()).toHaveLength(3);

    const sent = (updateWorkflow.mock.calls[0] as unknown[])[2] as Workflow['definition'];
    await act(async () => answer({ ...WORKFLOW, version: 4, definition: { ...WORKFLOW.definition, columns: sent.columns } }));
    expect(editor().getAttribute('data-dirty')).toBe('false');
    expect(rows()).toHaveLength(3);
    expect(labelled('Name').disabled).toBe(false);
  });

  it('has nothing to save when nothing changed', async () => {
    const workflow = fakeWorkflow({ definition: FAKE_STANDARD, allowed: ['UpdateWorkflow'] });
    await render({ ...propsWith(vi.fn()), workflow });
    await press1(row('review'));
    expect(editor().getAttribute('data-dirty')).toBe('false');
    expect(button('Save').disabled).toBe(true);
  });
});

/** A workflow of the two views: each edits Standard the same way, and the save sends the same. */
describe('the two views', () => {
  const workflow = () => fakeWorkflow({ definition: FAKE_STANDARD, allowed: ['UpdateWorkflow'] });
  const sentBy = async (view: 'stages' | 'graph', edit: () => Promise<void>): Promise<WorkflowDefinition> => {
    const updateWorkflow = vi.fn(async (_ws: string, _id: number, definition: WorkflowDefinition) => ({ ...workflow(), version: 2, definition }));
    await render({ ...propsWith(updateWorkflow as never), workflow: workflow(), view });
    await edit();
    await click('Save');
    const sent = updateWorkflow.mock.calls[0][2];
    await act(async () => root?.unmount());
    host?.remove();
    root = null;
    return sent;
  };
  /** The same in both: in the sheet. */
  const inTheSheet = async () => {
    await type(labelled('Name'), 'Check');
    await press1(option('Tasks can be archived'));
    await press1(button('Add agent'));
    await choose(labelled('What it does'), 'helps');
    await press1(sheet()!.querySelector('button')!);
  };

  it('write the same definition', async () => {
    const list = await sentBy('stages', async () => {
      // A new stage after Ready, moved one place later, connected to QA, and the link out of Done removed.
      await press1(row('ready'));
      await press1(button('Add stage'));
      await inTheSheet();
      await press1(button('Later'));
      await choose(labelled('Connect to'), 'qa');
      await press1(button('Connect'));
      await press1(option('It needs a note'));
      await press1(row('done'));
      await press1([...sheet()!.querySelectorAll('button')].find((each) => each.textContent === 'Back to In progress')!);
      await press1(button('Remove the link'));
      await press1(row('security'));
      await press1(button('Earlier'));
    });
    const graph = await sentBy('graph', async () => {
      await act(async () => canvas.onOpen({ kind: 'column', id: 'ready' }));
      await press1(button('Add stage'));
      await inTheSheet();
      await act(async () => canvas.onMove('check', 1));
      await act(async () => canvas.onConnect('check', 'qa'));
      await press1(option('It needs a note'));
      // A click on the graph takes the focus from the sheet.
      (document.activeElement as HTMLElement).blur();
      await act(async () => canvas.onSelect({ kind: 'edge', from: 'done', to: 'in_progress' }));
      await press('Delete');
      await act(async () => canvas.onSelect({ kind: 'column', id: 'security' }));
      await press('ArrowLeft', { altKey: true });
    });
    expect(graph).toEqual(list);
    expect(list.columns.map((column) => column.id)).toEqual(['incoming', 'scoping', 'ready', 'in_progress', 'check', 'security', 'review', 'qa', 'done']);
    expect(list.columns[4]).toMatchObject({ label: 'Check', final: true, agents: [{ id: 'check', role: 'helps' }] });
    expect(list.edges.find((edge) => edge.from === 'check')).toEqual({ from: 'check', to: 'qa', by: 'agents', note: true, approves: false, limit: null });
    expect(list.edges.some((edge) => edge.from === 'done')).toBe(false);
  });

  it('keep the selection and the open sheet from one to the other', async () => {
    const props = { ...propsWith(vi.fn()), workflow: workflow() };
    await render(props);
    await press1(row('qa'));
    await render({ ...props, view: 'graph' });
    expect(canvas.selection).toEqual({ kind: 'column', id: 'qa' });
    expect(labelled('Name').value).toBe('QA');
    await act(async () => canvas.onOpen({ kind: 'edge', from: 'review', to: 'in_progress' }));
    await render(props);
    expect(sheet()!.textContent).toContain('Back to In progress, with a note');
    expect(row('review').getAttribute('aria-current')).toBe('true');
  });

  it('show a refused element in red, with the way to it', async () => {
    const updateWorkflow = vi.fn(async () => {
      throw new WorkApiError('invalid', 422, 'Only forward links approve', { element: 'edge:security:in_progress' });
    });
    const props = { ...propsWith(updateWorkflow as never), workflow: workflow() };
    await render(props);
    await press1(button('Settings'));
    await type(labelled('Name'), 'Standard 2');
    await click('Save');
    expect(document.querySelector('[role="alert"]')!.textContent).toContain('Only forward links approve');
    expect(row('security').className).toContain('is-flagged');
    expect(row('security').querySelector('.work-flow-stage-link.is-flagged')!.textContent).toBe('Back to In progress, with a note');
    await render({ ...props, view: 'graph' });
    expect(canvas.flagged).toEqual({ kind: 'edge', from: 'security', to: 'in_progress' });
    await press1(button('Show it'));
    expect(sheet()!.textContent).toContain('Back to In progress, with a note');
  });
});

describe('a refused id', () => {
  const refuse = (element: string, message: string) =>
    propsWith(vi.fn(async () => Promise.reject(new WorkApiError('invalid', 422, message, { element }))) as never);
  const field = () => document.activeElement as HTMLInputElement;

  it('of an agent opens the line that holds it, and has the focus', async () => {
    await render(refuse('agent:work', "An agent's id can't be work: the work service signs with it. Give it another id."));
    await click('Add stage');
    await type(labelled('Name'), 'Work');
    await click('Add agent');
    expect(labelled('Internal name')).toBeNull();
    await press1(button('Save'));
    expect(field()).toBe(labelled('Internal name'));
    expect([field().value, field().getAttribute('aria-invalid')]).toEqual(['work', 'true']);
    // The reason is at the field too: the notice of the sheet can be out of sight.
    expect(field().parentElement!.querySelector('[role="alert"]')!.textContent).toContain('Give it another id');
    await type(field(), 'worker');
    expect(field().value).toBe('worker');
    expect(field().getAttribute('aria-invalid')).toBeNull();
    expect(field().parentElement!.querySelector('[role="alert"]')).toBeNull();
    expect(button('Internal name: worker')).toBeDefined();
  });

  it('of a stage opens its line too, and "Show it" goes back to the field', async () => {
    await render(refuse('column:work', "A column's id 'work' is fixed once saved."));
    await click('Add stage');
    await type(labelled('Name'), 'Work');
    await press1(button('Save'));
    expect(field()).toBe(labelled('Internal name'));
    // The sheet shows this stage already: only the focus moves.
    button('Show it').focus();
    await press1(button('Show it'));
    expect(field()).toBe(labelled('Internal name'));
  });

  it('is not what a refusal of something else opens: the sheet says why', async () => {
    await render(refuse('column:work', 'Only one column lands tasks: Build and Work both do.'));
    await click('Add stage');
    await type(labelled('Name'), 'Work');
    await press1(button('Save'));
    expect(labelled('Internal name')).toBeNull();
    expect(document.activeElement).toBe(sheet());
  });
});

describe('the keyboard', () => {
  it('Enter goes into the sheet that shows the stage already', async () => {
    await render({ ...propsWith(vi.fn()), view: 'graph' });
    await act(async () => canvas.onOpen({ kind: 'column', id: 'build' }));
    expect(sheet()!.contains(document.activeElement)).toBe(false);
    await press('Enter');
    expect(document.activeElement).toBe(labelled('Name'));
    (document.activeElement as HTMLElement).blur();
    await press('Enter');
    expect(document.activeElement).toBe(labelled('Name'));
  });

  const standard = () => ({ ...propsWith(vi.fn()), workflow: fakeWorkflow({ definition: FAKE_STANDARD, allowed: ['UpdateWorkflow'] }) });

  it('goes through the stages, into the sheet and back to the row', async () => {
    await render(standard());
    await press('j');
    expect(document.activeElement).toBe(row('incoming'));
    await press('ArrowDown');
    await press('j');
    await press('k');
    expect(document.activeElement).toBe(row('scoping'));
    expect(sheet()).toBeNull();
    await press('Enter');
    expect(document.activeElement).toBe(labelled('Name'));
    expect(labelled('Name').value).toBe('Scoping');
    // Also from a field, where the keys of the page do not act.
    await press('Escape');
    expect(sheet()).toBeNull();
    expect(document.activeElement).toBe(row('scoping'));
    await press('Enter');
    await press1(sheet()!.querySelector<HTMLElement>('[aria-label="Close the panel"]')!);
    expect(sheet()).toBeNull();
    expect(document.activeElement).toBe(row('scoping'));
    await press('ArrowDown', { altKey: true });
    expect(rows().map((each) => each.dataset.stageRow).slice(0, 3)).toEqual(['incoming', 'ready', 'scoping']);
    expect(document.activeElement).toBe(row('scoping'));
    await press('c');
    expect(document.activeElement).toBe(labelled('Connect to'));
  });

  it('acts on the row that Tab reaches', async () => {
    await render(standard());
    await act(async () => row('qa')!.focus());
    expect(sheet()).toBeNull();
    await press('Enter');
    expect(labelled('Name').value).toBe('QA');
  });

  it('a click on a row puts the focus in the sheet, and Escape gives it back', async () => {
    await render(standard());
    await press1(row('review'));
    expect(document.activeElement).toBe(sheet());
    await press('Escape');
    expect(document.activeElement).toBe(row('review'));
    await press('Delete');
    expect(row('review')).toBeUndefined();
    expect(document.activeElement).toBe(row('security'));
  });
});

describe('the sheet', () => {
  const standard = (extra: Partial<Workflow> = {}) => ({ ...propsWith(vi.fn()), workflow: fakeWorkflow({ definition: FAKE_STANDARD, allowed: ['UpdateWorkflow'], ...extra }) });

  it('takes the approval from a link that goes back now, and says so', async () => {
    await render(standard());
    await press1(row('security'));
    await press1([...sheet()!.querySelectorAll('button')].find((each) => each.textContent === 'To QA, approves')!);
    expect(option('It approves the work').getAttribute('aria-checked')).toBe('true');
    await choose(labelled('To'), 'scoping');
    expect(sheet()!.textContent).toContain('This link goes back now: it does not approve the work.');
    expect(option('It approves the work').getAttribute('aria-checked')).toBe('false');
    expect(option('It approves the work').getAttribute('aria-disabled')).toBe('true');
    // In progress has its link already: it is no choice.
    expect([...(labelled('To') as unknown as HTMLSelectElement).options].map((each) => each.value)).not.toContain('in_progress');
  });

  it('an empty "At most" is no limit, and a word is refused', async () => {
    await render(standard());
    await press1(row('review'));
    await press1([...sheet()!.querySelectorAll('button')].find((each) => each.textContent === 'Back to In progress, with a note')!);
    await type(labelled('At most'), '3');
    expect(sheet()!.querySelector('h2')!.textContent).toBe('Back to In progress, with a note, at most 3 times');
    await type(labelled('At most'), 'many');
    expect(button('Save').disabled).toBe(true);
    await type(labelled('At most'), '');
    expect(labelled('At most').placeholder).toBe('No limit');
    expect(editor().getAttribute('data-dirty')).toBe('false');
  });

  it('keeps the default workflow the default, with the reason', async () => {
    await render(standard());
    await press1(button('Settings'));
    expect(option('Default').getAttribute('aria-disabled')).toBe('true');
    expect(option('Default').title).toBe('Make another workflow the default.');
    await render({ ...standard(), workflow: WORKFLOW });
  });

  it('shows the fields of a reader, turned off', async () => {
    await render({ ...standard(), editable: false });
    await press1(row('scoping'));
    expect(labelled('Name').disabled).toBe(true);
    expect(option('A task can be split').getAttribute('aria-disabled')).toBe('true');
    expect(button('Save')).toBeUndefined();
    expect(button('Add agent')).toBeUndefined();
  });
});

describe('a phone', () => {
  it('adds a stage, gives it an agent, connects it and saves', async () => {
    const updateWorkflow = vi.fn(async (_ws: string, _id: number, definition: WorkflowDefinition) => ({ ...WORKFLOW, version: 4, definition }));
    await render({ ...propsWith(updateWorkflow as never), phone: true, view: 'graph' });
    expect(document.querySelector('[role="tablist"]')).toBeNull();
    expect(rows()).toHaveLength(2);
    await press1(button('Add stage'));
    await type(labelled('Name'), 'Review');
    await press1(button('Add agent'));
    await press1(sheet()!.querySelector('button')!);
    await choose(labelled('Connect to'), 'done');
    await press1(button('Connect'));
    await press1(sheet()!.querySelector<HTMLElement>('[aria-label="Close the panel"]')!);
    await click('Save');
    const sent = updateWorkflow.mock.calls[0][2];
    expect(sent.columns.map((column) => [column.id, column.agents.length])).toEqual([['build', 0], ['review', 1], ['done', 0]]);
    expect(sent.edges.at(-1)).toMatchObject({ from: 'review', to: 'done' });
  });
});

describe('leaving with changes that are not saved', () => {
  it('asks first, by a link and by a menu of the shell, and goes when the person agrees', async () => {
    await render(propsWith(vi.fn()));
    const link = document.querySelector<HTMLAnchorElement>('a[href="/workspace/ws/work/workflows"]')!;
    const go = vi.fn();
    mayLeave(go);
    expect(go).toHaveBeenCalledOnce();

    await click('Add stage');
    await press1(link);
    expect(document.querySelector('[role="dialog"]')!.textContent).toContain('Leave without saving?');
    expect(push).not.toHaveBeenCalled();
    await click('Stay');
    expect(rows()).toHaveLength(3);
    await press1(link);
    await click('Leave');
    expect(push).toHaveBeenCalledExactlyOnceWith('/workspace/ws/work/workflows');

    const menu = vi.fn();
    await act(async () => mayLeave(menu));
    expect(menu).not.toHaveBeenCalled();
    await click('Leave');
    expect(menu).toHaveBeenCalledOnce();

    const reload = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(reload);
    expect(reload.defaultPrevented).toBe(true);
    await click('Discard');
    const again = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(again);
    expect(again.defaultPrevented).toBe(false);
    mayLeave(go);
    expect(go).toHaveBeenCalledTimes(2);
  });
});
