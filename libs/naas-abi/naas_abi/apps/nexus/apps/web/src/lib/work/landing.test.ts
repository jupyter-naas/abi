// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import {
  NO_BUTTONS,
  checksInOrder,
  checksSummary,
  hasCard,
  landingButtons,
  landingIsOn,
  landingWords,
  mergeableWords,
  nothingToLand,
  safeLink,
} from './landing';
import { FAKE_DEFINITION } from './work.testkit';
import type { Landing, PullRequest, TaskLandingState, WorkflowDefinition } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

/** Standard's shape for the landing: QA opens the pull request, Done lands. */
const DEFINITION: WorkflowDefinition = {
  ...FAKE_DEFINITION,
  columns: FAKE_DEFINITION.columns.map((column) =>
    column.id === 'qa' ? { ...column, pull_request: true } : column.id === 'done' ? { ...column, lands: true } : column,
  ),
};

function landing(status: string, extra: Partial<Landing> = {}): Landing {
  return {
    task_id: 7,
    status,
    branch: 'task-7',
    started_at: '2026-12-01T10:00:00Z',
    base: 'main',
    commit: null,
    error: null,
    ended_at: null,
    git_refused: false,
    pull_request: null,
    pull_number: null,
    waiting: null,
    branch_note: null,
    version: 1,
    ...extra,
  };
}

function pull(extra: Partial<PullRequest> = {}): PullRequest {
  return {
    task_id: 7,
    number: 12,
    url: 'https://forge.example.test/acme/app/pulls/12',
    state: 'open',
    repository: 'acme/app',
    head: 'task-7',
    base: 'main',
    head_commit: 'a'.repeat(40),
    mergeable: true,
    checks: [],
    reason: null,
    failed: false,
    read_at: null,
    updated_at: null,
    held_reason: null,
    version: 1,
    ...extra,
  };
}

function state(extra: Partial<TaskLandingState> = {}): TaskLandingState {
  return { task_id: 7, landing: null, pull_request: null, opening: false, starting: false, ...extra };
}

const LAND = ['GetTask', 'LandTask'];

function buttons(stage: string, s: TaskLandingState, extra: { allowed?: string[]; archived?: boolean; history?: { kind: string; at: string }[] } = {}) {
  return landingButtons({
    allowed: extra.allowed ?? LAND,
    task: { stage, archived_at: extra.archived ? '2026-12-02T00:00:00Z' : null },
    definition: DEFINITION,
    state: s,
    history: extra.history ?? [],
  });
}

describe('landingButtons', () => {
  it('shows Land in the column that lands, with no landing yet, and after a conflict', () => {
    expect(buttons('done', state())).toEqual({ ...NO_BUTTONS, land: true });
    expect(buttons('done', state({ pull_request: pull() }))).toEqual({ ...NO_BUTTONS, land: true });
    expect(buttons('done', state({ landing: landing('conflict') }))).toEqual({ ...NO_BUTTONS, land: true });
  });

  it('shows Retry for a landing that failed', () => {
    expect(buttons('done', state({ landing: landing('failed', { error: 'checks failing' }), pull_request: pull() }))).toEqual({
      ...NO_BUTTONS,
      retry: true,
    });
  });

  it('shows Reopen and retry in place of Land or Retry when the pull request was closed without a merge', () => {
    const closed = pull({ state: 'closed' });
    expect(buttons('done', state({ landing: landing('failed'), pull_request: closed }))).toEqual({ ...NO_BUTTONS, reopen: true });
    expect(buttons('done', state({ pull_request: closed }))).toEqual({ ...NO_BUTTONS, reopen: true });
  });

  it('shows nothing while it lands, starts or is discarded, and after it landed or was discarded', () => {
    expect(buttons('done', state({ landing: landing('landing') }))).toEqual(NO_BUTTONS);
    expect(buttons('done', state({ starting: true }))).toEqual(NO_BUTTONS);
    expect(buttons('done', state({ landing: landing('discarding') }))).toEqual(NO_BUTTONS);
    expect(buttons('done', state({ landing: landing('landed') }))).toEqual(NO_BUTTONS);
    expect(buttons('done', state({ landing: landing('discarded') }))).toEqual(NO_BUTTONS);
    expect(buttons('done', state({ pull_request: pull({ state: 'merged' }) }))).toEqual(NO_BUTTONS);
  });

  it('shows Discard, and no Land, when its landing is off', () => {
    expect(buttons('done', state({ landing: landing('not_landed') }))).toEqual({ ...NO_BUTTONS, discard: true });
    const off = [{ kind: 'landing_off', at: '2026-12-01T10:00:00Z' }];
    expect(buttons('done', state({ landing: landing('failed') }), { history: off })).toEqual({ ...NO_BUTTONS, discard: true });
  });

  it("reads the answer's lands first: a change with no history line still counts", () => {
    // A coordinator turned it off: no "landing off" line.
    expect(buttons('done', state({ lands: false }))).toEqual({ ...NO_BUTTONS, discard: true });
    expect(buttons('done', state({ lands: false, landing: landing('failed') }))).toEqual({ ...NO_BUTTONS, discard: true });
    // On again, with no "landing on" line: the kept work lands.
    expect(buttons('done', state({ lands: true, landing: landing('not_landed') }))).toEqual({ ...NO_BUTTONS, land: true });
    const off = [{ kind: 'landing_off', at: '2026-12-01T10:00:00Z' }];
    expect(buttons('done', state({ lands: true }), { history: off })).toEqual({ ...NO_BUTTONS, land: true });
  });

  it('shows Land for work kept while its landing was off, once it is on again', () => {
    const history = [
      { kind: 'landing_off', at: '2026-12-01T10:00:00Z' },
      { kind: 'landing_on', at: '2026-12-01T11:00:00Z' },
    ];
    expect(buttons('done', state({ landing: landing('not_landed') }), { history })).toEqual({ ...NO_BUTTONS, land: true });
  });

  it('shows Retry of a pull request that did not open, in the column that opens it', () => {
    const failed = pull({ number: null, failed: true, reason: 'the forge did not answer' });
    expect(buttons('qa', state({ pull_request: failed }))).toEqual({ ...NO_BUTTONS, openAgain: true });
    expect(buttons('qa', state({ pull_request: failed, opening: true }))).toEqual(NO_BUTTONS);
    expect(buttons('qa', state({ pull_request: pull() }))).toEqual(NO_BUTTONS);
  });

  it('shows nothing outside the columns that open or land', () => {
    expect(buttons('review', state({ pull_request: pull({ failed: true }) }))).toEqual(NO_BUTTONS);
    expect(buttons('scoping', state())).toEqual(NO_BUTTONS);
  });

  it('hides every button from a person without LandTask, on an archived task, or before the read', () => {
    expect(buttons('done', state(), { allowed: ['GetTask', 'MoveTask'] })).toEqual(NO_BUTTONS);
    expect(buttons('done', state(), { archived: true })).toEqual(NO_BUTTONS);
    expect(
      landingButtons({ allowed: LAND, task: { stage: 'done', archived_at: null }, definition: DEFINITION, state: null, history: [] }),
    ).toEqual(NO_BUTTONS);
    expect(
      landingButtons({ allowed: null, task: { stage: 'done', archived_at: null }, definition: DEFINITION, state: state(), history: [] }),
    ).toEqual(NO_BUTTONS);
  });
});

describe('landingIsOn', () => {
  it("takes the answer's lands when it says", () => {
    const off = [{ kind: 'landing_off', at: '2026-12-01T10:00:00Z' }];
    expect(landingIsOn(state({ lands: true }), off)).toBe(true);
    expect(landingIsOn(state({ lands: false }), [])).toBe(false);
    expect(landingIsOn(state({ lands: true, landing: landing('not_landed') }), [])).toBe(true);
  });

  it('with an older API that does not say: the newest landing on or off of the history; of two at the same time, the later', () => {
    expect(landingIsOn(state(), [])).toBe(true);
    expect(landingIsOn(state({ lands: null }), [])).toBe(true);
    expect(landingIsOn(state({ landing: landing('not_landed') }), [])).toBe(false);
    expect(landingIsOn(state(), [{ kind: 'landing_off', at: '2026-12-01T10:00:00Z' }])).toBe(false);
    expect(
      landingIsOn(state(), [
        { kind: 'landing_on', at: '2026-12-01T10:00:00Z' },
        { kind: 'landing_off', at: '2026-12-01T10:00:00Z' },
      ]),
    ).toBe(false);
    expect(landingIsOn(state({ landing: landing('failed') }), [{ kind: 'moved', at: '2026-12-01T10:00:00Z' }])).toBe(true);
  });
});

describe('a task that finished with nothing to land', () => {
  const finished = state({ landing: landing('landed', { nothing: 'no_repository' }) });
  const inDone = { allowed: LAND, task: { stage: 'done', archived_at: null }, definition: DEFINITION, history: [] };

  it('is not called landed, and an older API that gives no reason is read as before', () => {
    expect(landingWords('landed', 'no_repository')).toEqual({ label: 'Nothing to land', tone: 'warning' });
    expect(landingWords('landed', null).label).toBe('Landed');
    expect(landingWords('failed', 'no_repository').label).toBe('Did not land');
    expect(nothingToLand(landing('landed'))).toBe(false);
    expect(nothingToLand(null)).toBe(false);
  });

  it('gives no Land and no Retry, with its landing on or off', () => {
    expect(landingButtons({ ...inDone, state: { ...finished, lands: true } })).toEqual(NO_BUTTONS);
    expect(landingButtons({ ...inDone, state: { ...finished, lands: false } })).toEqual(NO_BUTTONS);
  });
});

describe('the words of the card', () => {
  it('names each landing status', () => {
    expect(landingWords('landed')).toEqual({ label: 'Landed', tone: 'success' });
    expect(landingWords('failed').tone).toBe('destructive');
    expect(landingWords('something_new').label).toBe('something new');
  });

  it('says whether the pull request can merge', () => {
    expect(mergeableWords(true).label).toBe('Can merge');
    expect(mergeableWords(false).label).toBe('Has conflicts');
    expect(mergeableWords(null).label).toBe('Not known yet');
  });

  it('sums the checks, the worst first, and sorts them so', () => {
    const checks = [
      { name: 'lint', state: 'passing', link: null },
      { name: 'test', state: 'failing', link: null },
      { name: 'build', state: 'pending', link: null },
      { name: 'docs', state: 'passing', link: null },
    ];
    expect(checksSummary(checks)).toBe('1 failing, 1 running, 2 passing');
    expect(checksSummary([])).toBe('No checks');
    expect(checksInOrder(checks).map((c) => c.name)).toEqual(['test', 'build', 'docs', 'lint']);
  });

  it('links only http and https', () => {
    expect(safeLink('https://forge.example.test/pr/1')).toBe('https://forge.example.test/pr/1');
    expect(safeLink('javascript:alert(1)')).toBeNull();
    expect(safeLink('not a url')).toBeNull();
    expect(safeLink(null)).toBeNull();
  });

  it('shows a card only with a landing or a pull request, or one under way, or a button', () => {
    expect(hasCard(null)).toBe(false);
    expect(hasCard(state())).toBe(false);
    expect(hasCard(state({ opening: true }))).toBe(true);
    expect(hasCard(state({ pull_request: pull() }))).toBe(true);
    // Done, nothing started yet: Land shows, so the card does.
    expect(hasCard(state(), buttons('done', state()))).toBe(true);
    expect(hasCard(state(), buttons('qa', state()))).toBe(false);
  });
});
