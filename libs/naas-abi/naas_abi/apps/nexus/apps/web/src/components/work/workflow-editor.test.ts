// @vitest-environment jsdom
import { act, createElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { testText, withIntl } from '@/i18n/testing';
import { WorkApiError } from '@/lib/work/api';
import type { Workflow, WorkflowOptions } from '@/lib/work/types';
import { CONFLICT_MESSAGE } from '@/lib/work/workflow-save';
import { WorkflowEditor, type WorkflowEditorProps } from './workflow-editor';

// The canvas draws with React Flow, which needs a browser's layout: the toolbar is enough here.
vi.mock('./workflow-canvas', () => ({ WorkflowCanvas: () => null }));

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

let root: Root | null = null;
let host: HTMLDivElement | null = null;
afterEach(async () => {
  await act(async () => root?.unmount());
  host?.remove();
  root = null;
  host = null;
});

async function render(props: WorkflowEditorProps) {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  if (!root) {
    host = document.createElement('div');
    document.body.append(host);
    root = createRoot(host);
  }
  await act(async () => root!.render(withIntl(createElement(WorkflowEditor, props))));
}

const button = (text: string) =>
  [...document.querySelectorAll('button')].find((b) => b.textContent?.trim().endsWith(text)) as HTMLButtonElement;
const click = async (text: string) => act(async () => button(text).click());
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
      onSaved: vi.fn(),
      onReload,
    };
    await render(props);

    await click('Add column');
    expect(editor().getAttribute('data-dirty')).toBe('true');
    // The live re-read brings the other person's save.
    const newer: Workflow = { ...WORKFLOW, name: 'Flow 2', version: 4, definition: { ...WORKFLOW.definition, name: 'Flow 2' } };
    await render({ ...props, workflow: newer });
    expect(editor().getAttribute('data-dirty')).toBe('true');
    expect(editor().textContent).toContain('3 columns');

    await click('Save');
    expect(updateWorkflow).toHaveBeenCalledOnce();
    expect(updateWorkflow.mock.calls[0][3]).toBe(3);
    expect(editor().textContent).toContain(testText()(CONFLICT_MESSAGE));
    expect(onReload).toHaveBeenCalledOnce();
    // The draft starts again from the newest read.
    expect(editor().getAttribute('data-dirty')).toBe('false');
    expect(editor().textContent).toContain('2 columns');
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
      onSaved: vi.fn(),
      onReload: vi.fn(),
    };
    await render(props);
    await render({ ...props, workflow: { ...WORKFLOW, version: 4 } });
    await click('Add column');
    await click('Save');
    expect((updateWorkflow.mock.calls[0] as unknown[])[3]).toBe(4);
  });

  it('does not save while a number field is not a number, and says which', async () => {
    const updateWorkflow = vi.fn(async () => ({ ...WORKFLOW, version: 4 }));
    await render(propsWith(updateWorkflow));
    await click('Settings');
    const limit = labelled('Send-back limit');

    await type(limit, '');
    expect(editor().getAttribute('data-dirty')).toBe('true');
    expect(button('Save').disabled).toBe(true);
    expect(button('Save').title).toContain('The send-back limit is not a number');
    expect(limit.getAttribute('aria-invalid')).toBe('true');
    expect(document.querySelector('[role="alert"]')?.textContent).toBe('Type a whole number from 1 to 20.');
    expect(updateWorkflow).not.toHaveBeenCalled();

    await type(limit, '4');
    expect(button('Save').disabled).toBe(false);
    expect(document.querySelector('[role="alert"]')).toBeNull();
    await click('Save');
    const sent = (updateWorkflow.mock.calls[0] as unknown[])[2] as { send_back_limit: number };
    expect(sent.send_back_limit).toBe(4);
  });

  it('takes no change while a save runs, so the saved draft is the one sent', async () => {
    let answer: (stored: Workflow) => void = () => {};
    const updateWorkflow = vi.fn(() => new Promise<Workflow>((resolve) => (answer = resolve)));
    await render(propsWith(updateWorkflow));
    await click('Add column');
    await click('Settings');

    await click('Save');
    expect(button('Saving…').disabled).toBe(true);
    expect(button('Add column').disabled).toBe(true);
    expect(labelled('Name').disabled).toBe(true);
    await click('Add column');
    expect(editor().textContent).toContain('3 columns');

    const sent = (updateWorkflow.mock.calls[0] as unknown[])[2] as Workflow['definition'];
    await act(async () => answer({ ...WORKFLOW, version: 4, definition: { ...WORKFLOW.definition, columns: sent.columns } }));
    expect(editor().getAttribute('data-dirty')).toBe('false');
    expect(editor().textContent).toContain('3 columns');
    expect(labelled('Name').disabled).toBe(false);
  });
});
