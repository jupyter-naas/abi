// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import { fakeKept, fakeLanding, fakeTask } from '@/lib/work/work.testkit';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

import { ArchiveDialog } from './archive-dialog';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const LEAVES = 'It leaves the board.';
const dialog = () => document.querySelector('[role="dialog"]');
const archive = () => Array.from(dialog()?.querySelectorAll('button') ?? []).find((b) => b.textContent === 'Archive') as HTMLButtonElement;

async function open(landing: (id: number) => Promise<unknown>, subtasks: number[] = [], held: boolean[] = []) {
  const onConfirm = vi.fn();
  mounted = await mount(ArchiveDialog, {
    api: { landing: vi.fn(landing), checkSandboxes: vi.fn(async () => ({ items: held.map((only_copy) => fakeKept({ only_copy })) })) } as unknown as WorkApi,
    task: fakeTask(7, { title: 'Ship it', stage: 'done', subtask_ids: subtasks }),
    busy: false,
    onConfirm,
    onCancel: vi.fn(),
  });
  await mounted.flush();
  return onConfirm;
}

const state = (id: number, nothing: string | null) => ({ task_id: id, landing: fakeLanding(id, { status: 'landed', nothing }) });

describe('ArchiveDialog', () => {
  it('says that a task leaves the board, and nothing more when its work landed', async () => {
    const onConfirm = await open(async (id) => state(id, null));
    expect(dialog()?.textContent).toContain(LEAVES);
    expect(dialog()?.textContent).not.toContain('only copy');
    await mounted!.click(archive());
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('says that the only copy of the work goes too, of the task and of its subtasks', async () => {
    await open(async (id) => state(id, 'no_repository'), [8, 9]);
    expect(dialog()?.textContent).toContain('The only copy of its work, in its sandbox and files, goes too.');
    expect(dialog()?.textContent).toContain('The only copy of the work of 2 subtasks goes too.');
  });

  it('says that work that is not on the forge goes with the sandbox', async () => {
    await open(async (id) => state(id, null), [], [true]);
    expect(dialog()?.textContent).toContain('holds work that is not on the forge');
  });

  it('says that it could not check when the landing is not read', async () => {
    const onConfirm = await open(async () => Promise.reject(new WorkApiError('unavailable', 503, 'No answer')));
    expect(dialog()?.textContent).toContain('It could not be checked whether the only copy of its work goes too.');
    await mounted!.click(archive());
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('waits for the read before it lets the person confirm', async () => {
    const onConfirm = await open(() => new Promise(() => {}));
    expect(dialog()?.textContent).toContain('Checking whether the only copy of its work goes too…');
    expect(archive().disabled).toBe(true);
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
