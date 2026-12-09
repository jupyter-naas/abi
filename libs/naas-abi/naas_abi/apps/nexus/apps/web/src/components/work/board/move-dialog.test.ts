// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mount, type Mounted } from '@/lib/testing/mount';
import type { Task, WorkflowDefinition } from '@/lib/work/types';
import { MoveDialog } from './move-dialog';

const definition = {
  columns: [
    { id: 'incoming', label: 'Incoming', agents: [] },
    { id: 'scoping', label: 'Scoping', agents: [] },
    { id: 'ready', label: 'Ready', agents: [] },
    { id: 'build', label: 'Build', agents: [{ id: 'b', role: 'builds' }] },
    { id: 'done', label: 'Done', agents: [], final: true },
  ],
  edges: [
    { from: 'ready', to: 'build', by: 'you' },
    { from: 'build', to: 'done', by: 'you' },
  ],
} as unknown as WorkflowDefinition;

const task = { id: 7, title: 'Seven', stage: 'scoping' } as Task;

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

const focused = () => (document.activeElement as HTMLElement | null)?.dataset.stage;
async function press(key: string) {
  await act(async () => {
    document.activeElement?.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  });
}

describe('MoveDialog', () => {
  it('steps with ↑ and ↓ over the columns the task may go to only', async () => {
    const onMove = vi.fn();
    // MoveTask, not ApproveStage: Done (an approval) is refused; Scoping is where the task is.
    mounted = await mount(MoveDialog, { task, definition, allowed: ['MoveTask'], onMove, onClose: vi.fn() });
    await mounted.flush();
    (document.querySelector('[data-stage="incoming"]') as HTMLElement).focus();
    expect(focused()).toBe('incoming');
    await press('ArrowDown');
    expect(focused()).toBe('ready');
    await press('ArrowDown');
    expect(focused()).toBe('build');
    await press('ArrowDown');
    expect(focused()).toBe('build');
    await press('ArrowUp');
    await press('ArrowUp');
    expect(focused()).toBe('incoming');
    expect(onMove).not.toHaveBeenCalled();
  });

  it('moves with a number key, never to where it is or to a refused column', async () => {
    const onMove = vi.fn();
    mounted = await mount(MoveDialog, { task, definition, allowed: ['MoveTask'], onMove, onClose: vi.fn() });
    await mounted.flush();
    (document.querySelector('[data-stage="incoming"]') as HTMLElement).focus();
    await press('2');
    await press('5');
    expect(onMove).not.toHaveBeenCalled();
    await press('3');
    expect(onMove).toHaveBeenCalledWith('ready');
  });
});
