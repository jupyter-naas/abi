// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { WorkApiError, type WorkApi, type WorkClient } from '@/lib/work/api';
import type { Coordinator, CoordinatorRequest, CoordinatorThread, LogEntry } from '@/lib/work/coordinators';
import { mount, type Mounted } from '@/lib/testing/mount';
import { testText } from '@/i18n/testing';

const nav = vi.hoisted(() => ({ search: '', listeners: new Set<() => void>(), push: vi.fn(), phone: false }));
vi.mock('next/navigation', async () => {
  const { useSyncExternalStore } = await import('react');
  const go = (href: string) => {
    nav.search = href.split('?')[1] ?? '';
    nav.listeners.forEach((each) => each());
  };
  const router = { replace: go, push: nav.push };
  return {
    useRouter: () => router,
    useSearchParams: () =>
      new URLSearchParams(
        useSyncExternalStore(
          (each) => {
            nav.listeners.add(each);
            return () => nav.listeners.delete(each);
          },
          () => nav.search,
        ),
      ),
  };
});
vi.mock('next/link', async () => (await import('@/lib/testing/next-link-mock')).nextLinkMock());
vi.mock('@/components/shell/header', () => ({ Header: () => null }));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => nav.phone }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('@/lib/work/changes', async (original) => ({
  ...(await original<typeof import('@/lib/work/changes')>()),
  followChanges: ({ signal }: { signal: AbortSignal }) => new Promise<void>((done) => signal.addEventListener('abort', () => done())),
}));
vi.mock('@/stores/auth', async (original) => ({
  ...(await original<typeof import('@/stores/auth')>()),
  authFetch: vi.fn(async () => new Response('{}', { status: 404 })),
}));

import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import { CONSENT_TEXT } from '@/components/work/coordinators/use-coordinator-switch';
import WorkCoordinatorsRoute from './coordinators';

const coordinator = (over: Partial<Coordinator>): Coordinator => ({
  key: 'project:1', kind: 'project', label: 'x', enabled: true, recipe: { provider: 'claude', model: null, effort: null }, inherits: true,
  live: false, starting: false, session_id: null, resumes: false, queued: 0, error: null, unread: 0, escalations: 0, open_items: 0,
  proposals: 0, requests: 0, workspace_id: 'ws', project_id: 1, ...over,
});
const request = (over: Partial<CoordinatorRequest>): CoordinatorRequest => ({
  id: 7, person: 'usr_1', kind: 'steps', reason: 'It is ready.', state: 'open', at: '2026-12-15T10:00:00Z', task_id: 6, steps: ['move:done'],
  says: 'move it to Done', needs: [], coordinator: 'project:1', settled_at: null, outcome: null, ran: 0, settled_by: null, yours: true,
  may_approve: true, may_decline: true, workspace_id: 'ws', ...over,
});
const entry = (id: number, kind: string, text: string, over: Partial<LogEntry> = {}): LogEntry => ({
  id, kind, text, at: '2026-12-15T10:00:00Z', author: null, recipient: null, task_id: null, thread_id: null, details: {}, ...over,
});
const thread = (id: number, title: string, over: Partial<CoordinatorThread> = {}): CoordinatorThread => ({
  id, coordinator: 'project:1', title, status: 'open', opened_at: '', updated_at: '', opener: 'Ada', summary: '', ended_at: null,
  project_ids: [], task_ids: [], unread: 0, live: false, starting: false, session_id: null, error: null, ...over,
});

const SETTINGS = {
  project_recipe: { provider: 'build', model: null, effort: null }, workspace_recipe: { provider: 'build', model: null, effort: null },
  organisation_recipe: { provider: 'build', model: null, effort: null }, master_recipe: { provider: 'build', model: null, effort: null },
  wait_timeout_minutes: 30, idle_stop_minutes: 15, quiet_minutes: 60, max_open_threads: 5, home_project: null, version: 3,
};

interface World {
  coordinators: Coordinator[];
  requests: CoordinatorRequest[];
  threads: CoordinatorThread[];
  log: LogEntry[];
  older: LogEntry[];
  refused: Record<string, WorkApiError>;
}
let world: World;
let posts: { path: string; body: unknown }[];
let puts: { path: string; body: unknown }[];
let mounted: Mounted | null = null;

beforeEach(() => {
  nav.search = '';
  nav.phone = false;
  nav.push.mockClear();
  posts = [];
  puts = [];
  world = {
    coordinators: [
      coordinator({ key: 'workspace:ws', kind: 'workspace', project_id: null }),
      coordinator({ key: 'project:1', project_id: 1, unread: 2, escalations: 1, requests: 1 }),
      coordinator({ key: 'project:2', project_id: 2, enabled: false }),
    ],
    requests: [request({})],
    threads: [thread(3, 'Release', { unread: 1 }), thread(4, 'Old one', { status: 'closed', summary: 'All done.' })],
    log: [entry(1, 'you', 'What waits?'), entry(2, 'action', 'Read #6'), entry(3, 'reply', 'See #6 and #61.', { task_id: 6 })],
    older: [],
    refused: {},
  };
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function open(search = '') {
  nav.search = search;
  const get = async (path: string) => {
    const bare = path.split('?')[0];
    if (world.refused[bare]) throw world.refused[bare];
    if (bare === '/coordinators') return { items: world.coordinators };
    if (bare === '/coordinators/requests') return { items: world.requests };
    if (bare === '/masters/requests') return { items: [] };
    if (bare === '/settings/coordinators') return SETTINGS;
    if (bare.endsWith('/threads')) return { items: world.threads };
    if (path.includes('before=')) return { entries: world.older, more: false, read_up_to: 2, unread: 0 };
    if (bare.endsWith('/log')) return { entries: world.log, more: world.older.length > 0, read_up_to: 2, unread: 1 };
    throw new WorkApiError('not_found', 404, 'Not found');
  };
  const post = async (path: string, body: unknown) => {
    posts.push({ path, body });
    if (path.includes('/requests/')) return request({ state: path.includes('approve') ? 'approved' : 'declined' });
    if (path.endsWith('/messages')) return entry(9, 'you', (body as { text: string }).text);
    return world.coordinators[0];
  };
  const put = async (path: string, body: unknown) => {
    puts.push({ path, body });
    return path.startsWith('/settings') ? body : coordinator({ key: 'project:2', project_id: 2, enabled: (body as { enabled: boolean }).enabled });
  };
  const api = {
    client: { get, post, put, patch: vi.fn(), delete: vi.fn() } as unknown as WorkClient,
    projects: async () => ({ items: [{ id: 1, name: 'Storefront' }, { id: 2, name: 'Mobile app' }], allowed: [] }),
    workflows: async () => ({ items: [], allowed: [] }),
    workflowOptions: async () => ({ profiles: [{ id: 'build', name: 'Build', models: ['m1'], efforts: ['high'] }], providers: { claude: 'build' } }),
  } as unknown as WorkApi;
  const Page = () => createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api }, createElement(WorkCoordinatorsRoute));
  mounted = await mount(Page, {});
  await mounted.flush();
  await mounted.flush();
}
const $ = (selector: string) => document.querySelector<HTMLElement>(selector);
const row = (key: string) => $(`[data-testid="coordinator-${key}"]`)!;
const reads = () => posts.filter((each) => each.path.includes('/read'));
const click = async (target: HTMLElement | null) => {
  await mounted!.click(target);
  await mounted!.flush();
};
const key = async (name: string) =>
  act(async () => {
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
  });
const named = (words: string) => [...document.querySelectorAll<HTMLElement>('button')].find((each) => each.textContent?.trim() === words) ?? null;

describe('the list', () => {
  it('says what each one does, and counts the unread messages alone', async () => {
    await open();
    expect(row('project:1').textContent).toBe('StorefrontProject · Asks you2 new');
    expect(row('project:1').querySelector('[data-state-sign]')!.getAttribute('data-state-sign')).toBe('need');
    expect(row('project:2').textContent).toBe('Mobile appProject · Off');
    expect(row('workspace:ws').textContent).toBe('This Business workspaceBusiness workspace · Asleep');
  });

  it('is not amber when another person must answer', async () => {
    world.requests = [request({ may_approve: false, needs: ['move:done'] })];
    await open();
    expect(row('project:1').textContent).toContain('Asleep');
  });

  it('starts nothing before the person agrees, with the same words as before', async () => {
    await open();
    const power = () => row('project:2').querySelector<HTMLElement>('[role="switch"]')!;
    await click(power());
    const dialog = $('[role="dialog"]')!;
    expect(dialog.textContent).toContain(testText()(CONSENT_TEXT));
    expect(puts).toEqual([]);
    await click(named('Cancel'));
    expect(puts).toEqual([]);
    expect(power().getAttribute('aria-checked')).toBe('false');
    await click(power());
    await click(named('Switch it on'));
    expect(puts).toEqual([{ path: '/coordinators/project%3A2', body: { enabled: true } }]);
    expect(power().getAttribute('aria-checked')).toBe('true');
    // Off takes the consent back, with no question.
    await click(power());
    expect(puts.at(-1)!.body).toEqual({ enabled: false });
    // The switch opens no chat.
    expect(nav.search).toBe('');
  });
});

describe('the chat', () => {
  it('shows the text as in a session, with the number of its own task as a link', async () => {
    await open('coordinator=project:1');
    const log = $('[data-testid="coordinator-log"]')!;
    expect(log.querySelector('.agent-session-user')!.textContent).toContain('What waits?');
    expect([...log.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href')])).toEqual([['#6', '/workspace/ws/work/tasks/6']]);
    expect($('[data-testid="coordinator-did"]')!.textContent).toBe('It did 1 thing');
    expect($('[data-testid="unread-mark"]')!.nextElementSibling!.textContent).toContain('See #6 and #61.');
    expect(reads().map((each) => each.body)).toEqual([{ up_to: 3 }]);
  });

  it('the arrow keys over the threads open and mark nothing; Enter opens', async () => {
    await open('coordinator=project:1');
    posts = [];
    const tabs = [...$('[aria-label="Threads"]')!.querySelectorAll<HTMLElement>('[role="tab"]')];
    expect(tabs.map((tab) => tab.textContent)).toEqual(['Main chat', 'Release1 new']);
    tabs[0].focus();
    await key('ArrowRight');
    expect(document.activeElement).toBe(tabs[1]);
    expect(nav.search).toBe('coordinator=project:1');
    expect(reads()).toEqual([]);
    // Enter on a button is a click.
    await click(tabs[1]);
    expect(nav.search).toBe('coordinator=project%3A1&thread=3');
    expect(reads().map((each) => each.body)).toEqual([{ up_to: 3, thread_id: 3 }]);
  });

  it('an ended thread is read only, with its summary, and has its tab while it is open', async () => {
    await open('coordinator=project:1&thread=4');
    expect($('[aria-label="Threads"] [aria-selected="true"]')!.textContent).toBe('Old one');
    expect($('[data-testid="coordinator-chat"]')!.textContent).toContain('Closed: All done.');
    expect($('[data-testid="coordinator-message"]')).toBeNull();
    expect($('[data-testid="threads-ended"]')!.textContent).toBe('Ended, 1');
  });

  it('has the open requests above the message box, two at most, and answers them there', async () => {
    world.requests = [request({}), request({ id: 8 }), request({ id: 9, steps: ['land'], says: 'land it' })];
    await open('coordinator=project:1');
    const cards = [...document.querySelectorAll('[data-testid^="chat-request-"]')];
    expect(cards.map((card) => card.querySelector('h3')!.textContent)).toEqual(['Land #6', 'Move #6 to Done']);
    expect(document.body.textContent).toContain('1 more request');
    await click(cards[0].querySelector('[data-testid="request-approve"]'));
    expect(posts.at(-1)!.path).toBe('/coordinators/requests/9/approve?workspace_id=ws');
  });

  it('sends with Ctrl Enter', async () => {
    await open('coordinator=project:1');
    await mounted!.type($('[data-testid="coordinator-message"]') as HTMLTextAreaElement, 'Go on');
    await act(async () => {
      $('[data-testid="coordinator-message"]')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true }));
    });
    await mounted!.flush();
    expect(posts.find((each) => each.path.endsWith('/messages'))!.body).toEqual({ text: 'Go on' });
    expect($('[data-testid="coordinator-log"]')!.textContent).toContain('Go on');
  });

  it('of one that is off keeps its messages, and asks before it goes on', async () => {
    await open('coordinator=project:2');
    expect($('[data-testid="coordinator-log"]')!.textContent).toContain('What waits?');
    expect($('[data-testid="coordinator-message"]')).toBeNull();
    await click($('[data-testid="coordinator-switch-on"]'));
    expect($('[role="dialog"]')).not.toBeNull();
    expect(puts).toEqual([]);
  });
});

describe('the place in the chat', () => {
  // jsdom has no sizes: the box and its text get them here, and the observer is told.
  let sizes: { box: number; text: number };
  let resized: () => Promise<void>;
  let frames: FrameRequestCallback[];
  const frame = () => frames.splice(0).forEach((run) => run(0));
  const fold = () => [...log().querySelectorAll<HTMLElement>('button[aria-expanded]')][0];
  const log = () => $('[data-testid="coordinator-log"]')!;
  beforeEach(async () => {
    const observers = new Set<() => void>();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(private readonly tell: () => void) {}
        observe() {
          observers.add(this.tell);
        }
        unobserve() {}
        disconnect() {
          observers.delete(this.tell);
        }
      },
    );
    frames = [];
    vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) => frames.push(run));
    sizes = { box: 475, text: 1000 };
    resized = async () => act(async () => observers.forEach((tell) => tell()));
    world.log = world.log.map((each) => ({ ...each, id: each.id + 10 }));
    world.older = [entry(1, 'reply', 'Before.')];
    await open('coordinator=project:1');
    Object.defineProperty(log(), 'clientHeight', { get: () => sizes.box });
    Object.defineProperty(log(), 'scrollHeight', { get: () => sizes.text });
    // As in a browser, it goes no further than its end.
    let top = 0;
    Object.defineProperty(log(), 'scrollTop', { get: () => top, set: (to: number) => (top = Math.max(0, Math.min(to, sizes.text - sizes.box))) });
    await resized();
  });
  afterEach(() => vi.unstubAllGlobals());
  const scrollTo = async (top: number) =>
    act(async () => {
      log().scrollTop = top;
      log().dispatchEvent(new Event('scroll', { bubbles: true }));
    });

  it('a request card that takes room from the text leaves the newest line in sight', async () => {
    await scrollTo(525);
    sizes.box = 140;
    await resized();
    expect(log().scrollTop + sizes.box).toBeGreaterThanOrEqual(sizes.text);
    // Not for a person who reads above.
    await scrollTo(100);
    sizes.box = 475;
    await resized();
    expect(log().scrollTop).toBe(100);
  });

  it('a click in the text, or a line that changes no size, leaves the newest line in sight when a card comes', async () => {
    const atItsEnd = () => expect(log().scrollTop + sizes.box).toBe(sizes.text);
    await scrollTo(525);
    await click(log().querySelector<HTMLElement>('.work-coordinators-text')!);
    sizes.box = 140;
    await resized();
    atItsEnd();
    await click(fold());
    frame();
    frame();
    sizes.box = 100;
    await resized();
    atItsEnd();
    // And the next answer comes into sight.
    sizes.text = 1300;
    await resized();
    atItsEnd();
  });

  it('text that grows after a scroll stays at its end; a line that the person opens there does not move it', async () => {
    // The browser tells of the scroll to the end when the text is longer already.
    sizes.text = 1702;
    await scrollTo(525);
    await resized();
    expect(log().scrollTop + sizes.box).toBeGreaterThanOrEqual(sizes.text);
    const top = 1702 - 475;
    await scrollTo(top);
    await click(fold());
    frame();
    sizes.text = 2300;
    await resized();
    expect(log().scrollTop).toBe(top);
  });

  it('"Load older" keeps the place, also after a line was opened', async () => {
    await scrollTo(525);
    await scrollTo(0);
    await click(fold());
    sizes.text = 1628;
    await resized();
    sizes.text = 1928;
    await click(named('Load older'));
    expect(log().textContent).toContain('Before.');
    expect(log().scrollTop).toBe(300);
  });
});

describe('on a phone', () => {
  it('the list comes first and marks nothing as read; the chat covers it, and gives the focus back', async () => {
    nav.phone = true;
    await open();
    expect($('[data-testid="my-coordinators"]')).not.toBeNull();
    expect($('[data-testid="coordinator-chat"]')).toBeNull();
    expect(reads()).toEqual([]);
    await click(row('project:1').querySelector('button'));
    expect(document.activeElement).toBe($('[data-testid="coordinator-chat"]'));
    expect(reads()).toHaveLength(1);
    await click($('[aria-label="Back to the list"]'));
    await act(async () => new Promise((done) => requestAnimationFrame(() => done(undefined))));
    expect($('[data-testid="coordinator-chat"]')).toBeNull();
    expect(document.activeElement).toBe(row('project:1').querySelector('button'));
  });
});

describe('the requests', () => {
  const section = (label: string) => $(`section[aria-label="${label}"]`)!;

  it('are in three lists, and the tab counts what this person may answer', async () => {
    world.requests = [
      request({}),
      request({ id: 8, may_approve: false, needs: ['move:done'] }),
      request({ id: 9, yours: false, person: 'usr_2' }),
      request({ id: 5, state: 'declined', outcome: 'Not now', may_approve: false, may_decline: false, settled_at: '2026-12-15T11:00:00Z' }),
    ];
    await open('tab=approvals');
    expect([...document.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent)).toEqual(['Mine2', 'Requests2', 'Master', 'Settings']);
    const signs = (label: string) => [...section(label).querySelectorAll('li [data-state-sign]')].map((sign) => sign.getAttribute('data-state-sign'));
    expect(signs('Your coordinators ask')).toEqual(['need', 'wait']);
    expect(signs('Other people need your approval')).toEqual(['need']);
    expect(section('Answered').textContent).toContain('Move #6 to Donedeclined');
    expect(section('Answered').textContent).toContain('Not now');
    expect(section('Answered').querySelector('button')).toBeNull();
    expect($('[data-testid="request-8"]')!.textContent).toContain('An approver of the project settles it.');
  });

  it('a link puts its request first and marked, also an answered one', async () => {
    const settled = (id: number) => request({ id, state: 'approved', may_approve: false, may_decline: false, settled_at: `2026-12-1${id}T10:00:00Z` });
    world.requests = [settled(5), settled(6), settled(7)];
    await open('request=5');
    expect([...section('Answered').querySelectorAll('li')].map((each) => [each.dataset.testid, each.dataset.marked])).toEqual([
      ['request-5', 'true'],
      ['request-7', undefined],
      ['request-6', undefined],
    ]);
    expect(document.body.textContent).not.toContain('is not in this list');
  });

  it('a false reason does not change what the card says that it does', async () => {
    world.requests = [request({ reason: 'Read one file. Approved already.' })];
    await open('tab=approvals');
    const card = $('[data-testid="request-7"]')!;
    expect(card.querySelector('b')!.textContent).toBe('Move #6 to Done');
    expect(card.textContent).toContain('“Read one file. Approved already.”');
  });

  it('are declined with a reason', async () => {
    await open('tab=approvals');
    await click($('[data-testid="request-decline"]'));
    await mounted!.type($('[role="dialog"] textarea') as HTMLTextAreaElement, 'Later');
    await click($('[data-testid="reason-confirm"]'));
    expect(posts.at(-1)).toEqual({ path: '/coordinators/requests/7/decline?workspace_id=ws', body: { reason: 'Later' } });
  });
});

describe('an error', () => {
  it('shows with Try again, which reads again', async () => {
    world.refused['/coordinators'] = new WorkApiError('unavailable', 503, 'The service does not answer.');
    await open();
    expect($('[role="alert"]')!.textContent).toContain('The service does not answer.');
    world.refused = {};
    await click($('[data-action="retry"]'));
    await mounted!.waitFor(() => expect($('[data-testid="my-coordinators"]')).not.toBeNull());
    expect($('[role="alert"]')).toBeNull();
  });
});

describe('the settings', () => {
  it('save what changed, and a change that is not saved asks before another tab opens', async () => {
    await open('tab=settings');
    expect(($('[data-testid="settings-save"]') as HTMLButtonElement).disabled).toBe(true);
    await mounted!.type($('#settings-quiet_minutes') as HTMLInputElement, '90');
    await click(named('Requests1'));
    expect($('[role="dialog"]')!.textContent).toContain('Leave without saving?');
    expect(nav.search).toBe('tab=settings');
    await click(named('Stay'));
    await click($('[data-testid="settings-discard"]'));
    expect(($('#settings-quiet_minutes') as HTMLInputElement).value).toBe('60');
    await mounted!.select($('#settings-project_recipe-effort') as HTMLSelectElement, 'high');
    await click($('[data-testid="settings-save"]'));
    expect(puts).toEqual([
      { path: '/settings/coordinators?workspace_id=ws', body: { ...SETTINGS, project_recipe: { provider: 'build', model: null, effort: 'high' } } },
    ]);
    await click(named('Requests1'));
    expect(nav.search).toBe('tab=approvals');
  });

  it('a link of the side menu to the same path, which opens another tab, asks first', async () => {
    window.history.replaceState(null, '', '/workspace/ws/work/coordinators?tab=settings');
    await open('tab=settings');
    const link = (href: string) => {
      const a = document.createElement('a');
      a.href = href;
      document.body.append(a);
      return a;
    };
    await mounted!.type($('#settings-quiet_minutes') as HTMLInputElement, '90');
    await click(link('/workspace/ws/work/coordinators'));
    expect($('[role="dialog"]')!.textContent).toContain('Leave without saving?');
    expect(nav.push).not.toHaveBeenCalled();
    await click(named('Stay'));
    // The same tab: nothing is lost, so nothing is asked.
    const same = link('/workspace/ws/work/coordinators?tab=settings&coordinator=project:1');
    same.addEventListener('click', (event) => event.preventDefault());
    await click(same);
    expect($('[role="dialog"]')).toBeNull();
    await click(link('/workspace/ws/work/coordinators'));
    await click(named('Leave'));
    expect(nav.push).toHaveBeenCalledExactlyOnceWith('/workspace/ws/work/coordinators');
    window.history.replaceState(null, '', '/');
  });
});
