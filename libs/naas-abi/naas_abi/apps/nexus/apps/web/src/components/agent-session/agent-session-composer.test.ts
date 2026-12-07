// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { emptyView } from '@/lib/agent-sessions/reducer';
import type { AgentSession, ResourceLink } from '@/lib/agent-sessions/types';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
const toast = vi.fn();
vi.mock('@/components/ui/toast', () => ({ toast: (input: unknown) => toast(input) }));

const SESSION: AgentSession = {
  id: 's1',
  owner: 'u1',
  workspace_id: 'w1',
  profile_id: 'fake',
  title: 'A session',
  state: 'idle',
  mode: null,
  agent: null,
  current_turn_id: null,
  open_requests: [],
  last_seq: 0,
  created_at: '2026-12-07T10:00:00+00:00',
  updated_at: '2026-12-07T10:00:00+00:00',
  last_activity_at: '2026-12-07T10:00:00+00:00',
  machine_id: null,
  direct: false,
  environment_id: null,
  repository: null,
  branch: null,
};

vi.mock('./use-agent-session', () => ({
  useAgentSession: () => ({ session: SESSION, view: emptyView('idle'), error: null, follow: 'live', refresh: async () => SESSION }),
}));

import { AgentSessionView } from './agent-session-view';

/** A promise that the test settles. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  return { promise, resolve, reject };
}

const link = (name: string, size: number): ResourceLink => ({
  type: 'resource_link',
  uri: `file:///sandbox/.pastes/s1/0123456789ab/${name}`,
  name,
  mimeType: 'text/plain',
  size,
});

function fileOf(name: string, size: number, type = 'text/plain'): File {
  const file = new File(['x'], name, { type });
  Object.defineProperty(file, 'size', { value: size });
  return file;
}

let mounted: Mounted | null = null;
let uploads: Array<{ file: File; settle: ReturnType<typeof deferred<ResourceLink>> }> = [];
let api: AgentSessionsApi;

beforeEach(() => {
  uploads = [];
  toast.mockReset();
  api = {
    addFile: vi.fn((_sessionId: string, file: File) => {
      const settle = deferred<ResourceLink>();
      uploads.push({ file, settle });
      return settle.promise;
    }),
    prompt: vi.fn(async () => ({ turn_id: 't1' })),
  } as unknown as AgentSessionsApi;
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const q = <T extends Element = HTMLElement>(selector: string) => mounted!.host.querySelector<T>(selector);
const chips = () => Array.from(mounted!.host.querySelectorAll<HTMLElement>('[data-testid="agent-session-composer-files"] [data-testid="agent-session-file"]'));
const send = () => q<HTMLButtonElement>('[data-testid="agent-session-send"]')!;

async function paste(target: Element, data: { files: File[]; text?: string }) {
  const event = new Event('paste', { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'clipboardData', {
    value: { files: data.files, types: data.text ? ['text/plain'] : ['Files'], getData: () => data.text ?? '' },
  });
  await act(async () => {
    target.dispatchEvent(event);
  });
  return event;
}

async function drop(target: Element, files: File[]) {
  const event = new Event('drop', { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'dataTransfer', { value: { files, types: ['Files'] } });
  await act(async () => {
    target.dispatchEvent(event);
  });
}

async function pick(files: File[]) {
  const input = q<HTMLInputElement>('[data-testid="agent-session-file-input"]')!;
  Object.defineProperty(input, 'files', { value: files, configurable: true });
  await act(async () => {
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });
}

async function open() {
  mounted = await mount(AgentSessionView, { sessionId: 's1', api });
  await mounted.flush();
}

describe('AgentSessionView: files in the composer', () => {
  it('takes only the files of a paste: pasted text stays text', async () => {
    await open();
    const textarea = q('[data-testid="agent-session-composer"]')!;
    const textOnly = await paste(textarea, { files: [], text: 'hello' });
    expect(textOnly.defaultPrevented).toBe(false);
    expect(api.addFile).not.toHaveBeenCalled();
    expect(chips()).toHaveLength(0);

    const shot = await paste(textarea, { files: [fileOf('image.png', 3000, 'image/png')] });
    expect(shot.defaultPrevented).toBe(true);
    expect(api.addFile).toHaveBeenCalledTimes(1);
    expect(chips()).toHaveLength(1);
  });

  it('shows each chip uploading, then ready or failed; Send is off during an upload', async () => {
    await open();
    await mounted!.type(q('[data-testid="agent-session-composer"]'), 'files');
    expect(send().disabled).toBe(false);

    await drop(q('.agent-session-composer')!, [fileOf('report.pdf', 2048, 'application/pdf')]);
    await pick([fileOf('notes.txt', 10), fileOf('big.bin', 30)]);
    expect(api.addFile).toHaveBeenCalledTimes(3);
    expect(chips().map((c) => c.dataset.status)).toEqual(['uploading', 'uploading', 'uploading']);
    expect(chips()[0].querySelector('[data-testid="agent-session-file-remove"]')).toBeNull();
    expect(send().disabled).toBe(true);

    await act(async () => uploads[0].settle.resolve(link('report.pdf', 2048)));
    await act(async () => uploads[1].settle.resolve(link('notes.txt', 10)));
    expect(send().disabled).toBe(true); // one still uploads
    await act(async () => uploads[2].settle.reject(errorFromBody(502, { detail: { code: 'FILE_WRITE_FAILED', message: 'The sandbox refused it' } })));
    expect(chips().map((c) => c.dataset.status)).toEqual(['ready', 'ready', 'failed']);
    expect(chips()[2].textContent).toContain('The sandbox refused it');
    expect(send().disabled).toBe(false);

    // Remove: the failed chip, then a ready one.
    await mounted!.click(chips()[2].querySelector('[data-testid="agent-session-file-remove"]'));
    expect(chips().map((c) => c.textContent)).not.toContain('big.bin');
    await mounted!.click(chips()[1].querySelector('[data-testid="agent-session-file-remove"]'));
    expect(chips()).toHaveLength(1);

    await mounted!.click(send());
    await mounted!.flush();
    expect(api.prompt).toHaveBeenCalledWith('s1', [{ type: 'text', text: 'files' }, link('report.pdf', 2048)]);
    expect(chips()).toHaveLength(0);
    expect(q<HTMLTextAreaElement>('[data-testid="agent-session-composer"]')!.value).toBe('');
  });

  it('sends the links alone when there is no text', async () => {
    await open();
    await pick([fileOf('a.txt', 1)]);
    expect(send().disabled).toBe(true);
    await act(async () => uploads[0].settle.resolve(link('a.txt', 1)));
    expect(send().disabled).toBe(false);
    await mounted!.click(send());
    await mounted!.flush();
    expect(api.prompt).toHaveBeenCalledWith('s1', [link('a.txt', 1)]);
  });

  it('refuses a file over the limit with a toast, before any upload', async () => {
    await open();
    await pick([fileOf('huge.iso', 25 * 1024 * 1024 + 1), fileOf('small.txt', 5)]);
    expect(toast).toHaveBeenCalledTimes(1);
    expect(toast.mock.calls[0][0]).toMatchObject({ tone: 'error', title: 'This file is too big' });
    expect((toast.mock.calls[0][0] as { detail: string }).detail).toContain('huge.iso');
    expect(api.addFile).toHaveBeenCalledTimes(1);
    expect((api.addFile as ReturnType<typeof vi.fn>).mock.calls[0][1].name).toBe('small.txt');
    expect(chips()).toHaveLength(1);
  });
  it('holds ten files at most, also for two adds before a render; a failed chip takes no room', async () => {
    await open();
    const textarea = q('[data-testid="agent-session-composer"]')!;
    const form = q('.agent-session-composer')!;
    const many = (prefix: string, n: number) => Array.from({ length: n }, (_, i) => fileOf(`${prefix}-${i}.txt`, 4));
    // A paste and a drop in one batch: no render between them.
    await act(async () => {
      for (const [target, kind, files] of [
        [textarea, 'paste', many('a', 6)],
        [form, 'drop', many('b', 6)],
      ] as const) {
        const event = new Event(kind, { bubbles: true, cancelable: true });
        Object.defineProperty(event, kind === 'paste' ? 'clipboardData' : 'dataTransfer', {
          value: { files, types: ['Files'], getData: () => '' },
        });
        target.dispatchEvent(event);
      }
    });
    expect(api.addFile).toHaveBeenCalledTimes(10);
    expect(chips()).toHaveLength(10);
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: 'A message has at most 10 files' }));

    // A failed chip frees its room.
    await act(async () => uploads[0].settle.reject(errorFromBody(502, { detail: { code: 'FILE_WRITE_FAILED', message: 'No' } })));
    await pick([fileOf('c.txt', 4)]);
    expect(api.addFile).toHaveBeenCalledTimes(11);
  });

  it('takes no file while a message is sent, and clears only the chips it sent', async () => {
    await open();
    await pick([fileOf('a.txt', 1)]);
    await act(async () => uploads[0].settle.resolve(link('a.txt', 1)));
    const sent = deferred<{ turn_id: string }>();
    (api.prompt as ReturnType<typeof vi.fn>).mockImplementationOnce(() => sent.promise);
    await mounted!.click(send());
    expect(q<HTMLButtonElement>('[data-testid="agent-session-attach"]')!.disabled).toBe(true);

    await drop(q('.agent-session-composer')!, [fileOf('late.txt', 1)]);
    await pick([fileOf('late-2.txt', 1)]);
    expect(api.addFile).toHaveBeenCalledTimes(1);
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ title: 'Add files when the agent waits for your message' }));

    await act(async () => sent.resolve({ turn_id: 't1' }));
    await mounted!.flush();
    expect(api.prompt).toHaveBeenCalledWith('s1', [link('a.txt', 1)]);
    expect(chips()).toHaveLength(0);
    // After the send, files are taken again.
    await pick([fileOf('next.txt', 1)]);
    expect(api.addFile).toHaveBeenCalledTimes(2);
  });
});
