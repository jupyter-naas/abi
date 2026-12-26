// @vitest-environment jsdom
/**
 * Organization › Workspaces › Default features (#1936): the features a new workspace starts
 * with. Save sends the ticked ones and closes; Reset goes back to the configuration's; a
 * failed read or save says so.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { useAuthStore, type User } from '@/stores/auth';
import { DefaultFeaturesDialog } from './default-features-dialog';

const admin: User = { id: 'admin', email: 'admin@example.invalid', name: 'Admin', createdAt: new Date() };
const answer = (selected: string[], custom: boolean) => ({
  features: ['chat', 'files', 'maps'].map((key) => ({ key, selected: selected.includes(key) })),
  custom,
});

const API = { read: 200, write: 200, custom: true, sent: [] as unknown[] };
const onClose = vi.fn();
let mounted: Mounted | null = null;

beforeEach(() => {
  Object.assign(API, { read: 200, write: 200, custom: true, sent: [] });
  onClose.mockClear();
  useAuthStore.setState({ user: admin, csrfToken: 'csrf-admin', isAuthenticated: true });
  vi.stubGlobal('fetch', vi.fn(async (input: string, init?: RequestInit) => {
    expect(new URL(input).pathname).toBe('/api/organizations/acme/new-workspace-features');
    if (init?.method !== 'PUT') return Response.json(answer(['chat'], API.custom), { status: API.read });
    const { features } = JSON.parse(String(init.body));
    API.sent.push(features);
    return Response.json(answer(features ?? ['chat', 'files', 'maps'], features !== null), { status: API.write });
  }));
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

async function open() {
  mounted = await mount(DefaultFeaturesDialog, { orgId: 'acme', onClose });
  await settle();
}
async function settle() {
  for (let i = 0; i < 10; i += 1) await mounted!.flush();
}
const dialog = () => document.querySelector('[role="dialog"]')!;
const box = (label: string) =>
  [...dialog().querySelectorAll('label')].find((node) => node.textContent === label)!.querySelector('input')!;
const button = (label: string) =>
  [...dialog().querySelectorAll('button')].find((node) => node.textContent === label);
async function press(node: Element | undefined) {
  await mounted!.click(node ?? null);
  await settle();
}

describe('Default features of new workspaces', () => {
  it('saves the ticked features and closes', async () => {
    await open();
    expect([box('Chat').checked, box('Files').checked]).toEqual([true, false]);
    expect(button('Save')!.disabled).toBe(true);
    await press(box('Files'));
    await press(button('Save'));
    expect(API.sent).toEqual([['chat', 'files']]);
    expect(onClose).toHaveBeenCalledOnce();
  });

  it('ticks and clears them all', async () => {
    await open();
    expect(box('Select all').indeterminate).toBe(true);
    await press(box('Select all'));
    expect([box('Chat').checked, box('Files').checked, box('Maps').checked]).toEqual([true, true, true]);
    await press(box('Select all'));
    await press(button('Save'));
    expect(API.sent).toEqual([[]]);
  });

  it('lets an organization take the configuration\'s features as its own choice', async () => {
    API.custom = false;
    await open();
    await press(button('Save'));
    expect(API.sent).toEqual([['chat']]);
  });

  it('resets to the configuration, shown before closing; nothing to reset without a choice', async () => {
    await open();
    await press(button('Reset'));
    expect(API.sent).toEqual([null]);
    expect(onClose).not.toHaveBeenCalled();
    expect(box('Files').checked).toBe(true);
    expect(button('Reset')).toBeUndefined();
  });

  it('keeps the choice when the save fails', async () => {
    API.write = 500;
    await open();
    await press(box('Files'));
    await press(button('Save'));
    expect(dialog().textContent).toContain('Failed to save the default features.');
    expect(box('Files').checked).toBe(true);
    expect(onClose).not.toHaveBeenCalled();
  });

  it('says a failed read failed and saves nothing', async () => {
    API.read = 503;
    await open();
    expect(dialog().querySelector('[role="alert"]')?.textContent).toContain('Failed to load the default features.');
    expect(button('Save')!.disabled).toBe(true);
    API.read = 200;
    await press(dialog().querySelector('[data-action="retry"]')!);
    expect(box('Chat').checked).toBe(true);
  });
});
