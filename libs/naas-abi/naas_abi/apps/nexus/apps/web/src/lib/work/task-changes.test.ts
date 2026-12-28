// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import {
  MAX_COMMENTS,
  MAX_COMMENT_LINES,
  NO_DRAFTS,
  addDraft,
  afterSend,
  anchorLabel,
  anchorOf,
  canSendBack,
  draftsInOrder,
  draftsKey,
  editDraft,
  fileWithoutDiff,
  hasDrafts,
  keptSince,
  landingChangeReads,
  newerHead,
  parsePatch,
  placeComments,
  readDrafts,
  removeDraft,
  roundChoices,
  roundComments,
  sameCommit,
  selectLine,
  sendBackInput,
  sendRefusal,
  setDraftBody,
  taskChangeNames,
  writeDrafts,
  type Anchor,
  type DraftStorage,
  type Drafts,
  type LineSelection,
} from './task-changes';
import { FAKE_DEFINITION, fakeAgent } from './work.testkit';
import type { ChangedFile, LineComment, Round, WorkflowDefinition } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const PATCH = [
  '@@ -1,4 +1,5 @@',
  ' one',
  '-two',
  '+TWO',
  '+two and a half',
  ' three',
  ' four',
  '@@ -10,3 +11,3 @@ def tail():',
  ' ten',
  '-eleven',
  '+ELEVEN',
  ' twelve',
  '\\ No newline at end of file',
  '',
].join('\n');

const HEAD = 'a'.repeat(40);

function file(extra: Partial<ChangedFile> = {}): ChangedFile {
  return {
    path: 'src/a.py',
    old_path: null,
    status: 'modified',
    additions: 3,
    deletions: 2,
    patch: PATCH,
    binary: false,
    too_large: false,
    ...extra,
  };
}

function round(number: number, extra: Partial<Round> = {}): Round {
  return {
    number,
    task_id: 7,
    author: 'you',
    at: '2026-12-01T10:00:00Z',
    source: 'qa',
    target: 'review',
    by_id: 'u1',
    by_name: 'Ada',
    by_you: false,
    head: HEAD,
    note: null,
    ...extra,
  };
}

function comment(extra: Partial<LineComment> = {}): LineComment {
  return { path: 'src/a.py', side: 'new', line: 2, end_line: 3, commit: HEAD, text: 'TWO\ntwo and a half', body: 'Why?', ...extra };
}

describe('parsePatch', () => {
  it('numbers each line on its side, hunk by hunk', () => {
    const hunks = parsePatch(PATCH);
    expect(hunks).toHaveLength(2);
    expect(hunks[0].header).toBe('@@ -1,4 +1,5 @@');
    expect(hunks[0].rows.map((r) => [r.kind, r.old, r.new, r.text])).toEqual([
      ['context', 1, 1, 'one'],
      ['del', 2, null, 'two'],
      ['add', null, 2, 'TWO'],
      ['add', null, 3, 'two and a half'],
      ['context', 3, 4, 'three'],
      ['context', 4, 5, 'four'],
    ]);
    expect(hunks[1].rows.map((r) => [r.kind, r.old, r.new])).toEqual([
      ['context', 10, 11],
      ['del', 11, null],
      ['add', null, 12],
      ['context', 12, 13],
      ['mark', null, null],
    ]);
  });

  it('skips a diff head, reads CRLF, and keeps an empty line inside a hunk as a kept line', () => {
    const hunks = parsePatch('diff --git a/x b/x\r\n--- a/x\r\n+++ b/x\r\n@@ -1,2 +1,2 @@\r\n a\r\n\r\n+b\r\n');
    expect(hunks).toHaveLength(1);
    expect(hunks[0].rows.map((r) => [r.kind, r.old, r.new, r.text])).toEqual([
      ['context', 1, 1, 'a'],
      ['context', 2, 2, ''],
      ['add', null, 3, 'b'],
    ]);
  });

  it('gives no hunk for a patch without one', () => {
    expect(parsePatch('')).toEqual([]);
    expect(parsePatch('Binary files differ')).toEqual([]);
  });
});

describe('fileWithoutDiff', () => {
  it('says why a file shows no diff: too large, binary, none from the forge, no line changed', () => {
    expect(fileWithoutDiff(file())).toBeNull();
    expect(fileWithoutDiff(file({ patch: null, too_large: true }))).toMatch(/too large/);
    expect(fileWithoutDiff(file({ patch: null, binary: true }))).toMatch(/binary/);
    expect(fileWithoutDiff(file({ patch: null }))).toMatch(/no diff/);
    expect(fileWithoutDiff(file({ patch: '' }))).toMatch(/No line changed/);
  });
});

describe('selectLine and anchorOf', () => {
  const hunks = parsePatch(PATCH);
  const point = (line: number, side: 'new' | 'old' = 'new', hunk = 0) => ({ path: 'src/a.py', side, hunk, line });

  it('selects one line, on the new or the old side', () => {
    const one = selectLine(null, point(2), false);
    expect(one).toEqual({ path: 'src/a.py', side: 'new', hunk: 0, anchor: 2, start: 2, end: 2 });
    expect(anchorOf(hunks, one)).toEqual({ path: 'src/a.py', side: 'new', line: 2, end_line: 2, text: 'TWO' });
    const old = selectLine(null, point(2, 'old'), false);
    expect(anchorOf(hunks, old)).toEqual({ path: 'src/a.py', side: 'old', line: 2, end_line: 2, text: 'two' });
  });

  it('extends a range from its anchor with Shift, up or down, and quotes one text line for each line', () => {
    const start = selectLine(null, point(4), false);
    const range = selectLine(start, point(2), true);
    expect(range).toMatchObject({ anchor: 4, start: 2, end: 4 });
    expect(anchorOf(hunks, range)).toEqual({
      path: 'src/a.py',
      side: 'new',
      line: 2,
      end_line: 4,
      text: 'TWO\ntwo and a half\nthree',
    });
    // Again from the same anchor: the range moves, the anchor stays.
    expect(selectLine(range, point(5), true)).toMatchObject({ anchor: 4, start: 4, end: 5 });
  });

  it('starts a new selection for a click without Shift, on the other side, in another hunk or file', () => {
    const start = selectLine(null, point(2), false);
    expect(selectLine(start, point(4), false)).toMatchObject({ start: 4, end: 4, anchor: 4 });
    expect(selectLine(start, point(3, 'old'), true)).toMatchObject({ side: 'old', start: 3, end: 3 });
    expect(selectLine(start, point(12, 'new', 1), true)).toMatchObject({ hunk: 1, start: 12, end: 12 });
    expect(selectLine(start, { ...point(3), path: 'b.py' }, true)).toMatchObject({ path: 'b.py', start: 3, end: 3 });
  });

  it('refuses a range with lines outside its hunk, or over 500 lines', () => {
    const outside: LineSelection = { path: 'src/a.py', side: 'new', hunk: 0, anchor: 4, start: 4, end: 9 };
    expect(anchorOf(hunks, outside)).toHaveProperty('refusal');
    const long: LineSelection = { ...outside, start: 1, end: MAX_COMMENT_LINES + 1 };
    expect((anchorOf(hunks, long) as { refusal: string }).refusal).toMatch(/at most 500 lines/);
    expect(anchorOf(hunks, { ...outside, hunk: 5, start: 1, end: 1 })).toHaveProperty('refusal');
  });

  it('names an anchor as path:line or path:line-end, and the old side', () => {
    expect(anchorLabel(comment())).toBe('src/a.py:2-3');
    expect(anchorLabel(comment({ end_line: 2 }))).toBe('src/a.py:2');
    expect(anchorLabel(comment({ end_line: null, side: 'old' }))).toBe('src/a.py:2 (old)');
  });
});

describe('placeComments', () => {
  const hunks = parsePatch(PATCH);

  it('puts a comment under the row of its last line, when the diff is of its commit and file', () => {
    const placed = placeComments('src/a.py', hunks, [comment()], HEAD, true);
    expect([...placed.keys()]).toEqual(['0:3']);
    // The short form of the head is the same commit.
    expect(placeComments('src/a.py', hunks, [comment({ commit: HEAD.slice(0, 7) })], HEAD, true).size).toBe(1);
  });

  it('leaves out a comment of another commit, another file, or lines the diff does not hold', () => {
    expect(placeComments('src/a.py', hunks, [comment({ commit: 'b'.repeat(40) })], HEAD, true).size).toBe(0);
    expect(placeComments('src/b.py', hunks, [comment()], HEAD, true).size).toBe(0);
    expect(placeComments('src/a.py', hunks, [comment({ line: 5, end_line: 11 })], HEAD, true).size).toBe(0);
  });

  it('places an old-side comment only on the whole diff', () => {
    const old = comment({ side: 'old', line: 11, end_line: 11 });
    expect([...placeComments('src/a.py', hunks, [old], HEAD, true).keys()]).toEqual(['1:1']);
    expect(placeComments('src/a.py', hunks, [old], HEAD, false).size).toBe(0);
  });
});

describe('drafts', () => {
  const anchor: Anchor = { path: 'src/a.py', side: 'new', line: 2, end_line: 3, text: 'TWO\ntwo and a half' };

  function memory(): DraftStorage & { items: Map<string, string> } {
    const items = new Map<string, string>();
    return {
      items,
      getItem: (key) => items.get(key) ?? null,
      setItem: (key, value) => void items.set(key, value),
      removeItem: (key) => void items.delete(key),
    };
  }

  it('adds, edits and removes a comment; each change drops the send key', () => {
    let drafts: Drafts = { ...NO_DRAFTS, key: 'k1' };
    drafts = addDraft(drafts, anchor, HEAD, '  Why?  ', 'd1');
    expect(drafts.key).toBeNull();
    expect(drafts.comments).toEqual([{ id: 'd1', ...anchor, commit: HEAD, body: 'Why?' }]);
    drafts = editDraft({ ...drafts, key: 'k2' }, 'd1', 'Why this?');
    expect(drafts.comments[0].body).toBe('Why this?');
    expect(drafts.key).toBeNull();
    drafts = removeDraft(drafts, 'd1');
    expect(drafts.comments).toEqual([]);
    expect(hasDrafts(drafts)).toBe(false);
    expect(hasDrafts(setDraftBody(drafts, 'Fix it'))).toBe(true);
    expect(setDraftBody(drafts, '')).toBe(drafts);
  });

  it('keeps them in the browser by workspace and task, and removes the entry when empty', () => {
    const storage = memory();
    const key = draftsKey('ws', 7);
    expect(key).toBe('work.review-drafts.ws.7');
    const drafts = addDraft(NO_DRAFTS, anchor, HEAD, 'Why?', 'd1');
    writeDrafts(storage, key, drafts);
    expect(readDrafts(storage, key)).toEqual(drafts);
    writeDrafts(storage, key, NO_DRAFTS);
    expect(storage.items.has(key)).toBe(false);
    expect(readDrafts(null, key)).toEqual(NO_DRAFTS);
  });

  it('drops what is not of their shape', () => {
    const storage = memory();
    storage.setItem('k', '{not json');
    expect(readDrafts(storage, 'k')).toEqual(NO_DRAFTS);
    storage.setItem('k', JSON.stringify({ body: 3, comments: [{ id: 'x', path: 'a', side: 'up' }, { ...anchor, id: 'ok', commit: HEAD, body: 'b' }], key: 'z' }));
    expect(readDrafts(storage, 'k')).toEqual({ body: '', comments: [{ ...anchor, id: 'ok', commit: HEAD, body: 'b' }], key: 'z' });
  });

  it('a storage that refuses a write loses nothing in the page', () => {
    const refusing: DraftStorage = {
      getItem: () => null,
      setItem: () => {
        throw new Error('full');
      },
      removeItem: () => undefined,
    };
    expect(() => writeDrafts(refusing, 'k', setDraftBody(NO_DRAFTS, 'x'))).not.toThrow();
  });

  it('after a send, keeps only what was written while it was on its way', () => {
    let sent = addDraft(NO_DRAFTS, anchor, HEAD, 'Sent one', 'd1');
    sent = { ...setDraftBody(sent, 'The note'), key: 'k1' };
    expect(afterSend(sent, sent)).toEqual(NO_DRAFTS);
    // During the send: a new comment, and a change of a sent comment.
    let during = addDraft(sent, { ...anchor, line: 3, end_line: 3, text: 'three' }, HEAD, 'Written later', 'd2');
    during = editDraft(during, 'd1', 'Sent one, changed');
    const after = afterSend(during, sent);
    expect(after.comments.map((c) => [c.id, c.body])).toEqual([
      ['d1', 'Sent one, changed'],
      ['d2', 'Written later'],
    ]);
    expect(after.body).toBe('');
    expect(after.key).toBeNull();
    // A note changed during the send stays.
    expect(afterSend(setDraftBody(sent, 'The note, and more'), sent).body).toBe('The note, and more');
  });

  it('sends the note and the comments in the diff order, each with its end line, and the key', () => {
    let drafts = addDraft(NO_DRAFTS, { ...anchor, path: 'src/b.py', line: 1, end_line: 1, text: 'x' }, HEAD, 'B', 'd1');
    drafts = addDraft(drafts, { ...anchor, side: 'old', line: 2, end_line: 2, text: 'two' }, HEAD, 'old one', 'd2');
    drafts = addDraft(drafts, anchor, HEAD, 'new one', 'd3');
    drafts = setDraftBody(drafts, '  Please fix  ');
    expect(draftsInOrder(drafts.comments).map((c) => c.id)).toEqual(['d3', 'd2', 'd1']);
    const input = sendBackInput(drafts, 'key-1');
    expect(input.body).toBe('Please fix');
    expect(input.idempotency_key).toBe('key-1');
    expect(input.comments[0]).toEqual({
      path: 'src/a.py',
      side: 'new',
      line: 2,
      end_line: 3,
      commit: HEAD,
      text: 'TWO\ntwo and a half',
      body: 'new one',
    });
    expect(input.comments.map((c) => c.body)).toEqual(['new one', 'old one', 'B']);
    expect(input.comments.every((c) => !('id' in c))).toBe(true);
  });

  it('refuses a send with nothing in it, too many comments, or an empty comment', () => {
    expect(sendRefusal(NO_DRAFTS)).toMatch(/Write a note/);
    expect(sendRefusal(setDraftBody(NO_DRAFTS, 'Fix it'))).toBeNull();
    let many = NO_DRAFTS;
    for (let i = 0; i <= MAX_COMMENTS; i += 1) many = addDraft(many, anchor, HEAD, 'x', `d${i}`);
    expect(sendRefusal(many)).toMatch(/at most 100 comments/);
    const empty = addDraft(NO_DRAFTS, anchor, HEAD, '   ', 'd1');
    expect(sendRefusal(empty)).toMatch(/src\/a.py:2-3 has no text/);
  });
});

describe('canSendBack', () => {
  const definition: WorkflowDefinition = {
    ...FAKE_DEFINITION,
    columns: FAKE_DEFINITION.columns.map((column) =>
      column.id === 'review'
        ? { ...column, agents: [fakeAgent('builder')] }
        : column.id === 'qa'
          ? { ...column, agents: [{ ...fakeAgent('qa'), role: 'reviews' as const }] }
          : column.id === 'scoping'
            ? { ...column, agents: [{ ...fakeAgent('scoping'), role: 'plans' as const }] }
            : column,
    ),
  };
  const both = ['AddNote', 'MoveTask'];

  it('needs AddNote and MoveTask, and a column after the build column that is not final', () => {
    expect(canSendBack(both, definition, 'qa')).toBe(true);
    expect(canSendBack(['AddNote'], definition, 'qa')).toBe(false);
    expect(canSendBack(['MoveTask'], definition, 'qa')).toBe(false);
    expect(canSendBack(both, definition, 'review')).toBe(false);
    expect(canSendBack(both, definition, 'scoping')).toBe(false);
    expect(canSendBack(both, definition, 'done')).toBe(false);
    expect(canSendBack(both, null, 'qa')).toBe(false);
  });

  it('is never possible in a workflow with no column whose agent builds', () => {
    const none = { ...definition, columns: definition.columns.map((c) => ({ ...c, agents: [] })) };
    expect(canSendBack(both, none, 'qa')).toBe(false);
  });
});

describe('rounds', () => {
  it('offers All changes, then each round with a head, the newest first', () => {
    const rounds = [round(1), round(2, { head: null }), round(3)];
    expect(roundChoices(rounds)).toEqual([
      { since: null, label: 'All changes' },
      { since: 3, label: 'Since round 3' },
      { since: 1, label: 'Since round 1' },
    ]);
    expect(roundChoices([])).toEqual([{ since: null, label: 'All changes' }]);
  });

  it('keeps a chosen round only while it has a head', () => {
    expect(keptSince(null, [round(1)])).toBeNull();
    expect(keptSince(1, null)).toBe(1);
    expect(keptSince(1, [round(1)])).toBe(1);
    expect(keptSince(1, [round(1, { head: null })])).toBeNull();
    expect(keptSince(4, [round(1)])).toBeNull();
  });

  it('gives each earlier comment its round', () => {
    const note = { id: 1, task_id: 7, author: 'you', kind: 'note', body: '', created_at: '', by_id: null, by_name: null, by_you: false };
    const rounds = [round(1, { note: { ...note, comments: [comment()] } }), round(2)];
    expect(roundComments(rounds)).toEqual([{ ...comment(), round: 1 }]);
  });
});

describe('live', () => {
  const change = (collection: string, id: string, extra = {}) => ({
    workspace: 'ws',
    project: 1,
    documents: [{ collection, id }],
    ...extra,
  });

  it('reads the landing again for its landing or pull request, or its whole project', () => {
    expect(landingChangeReads(change('task_landings', '7'), 7, 1)).toBe(true);
    expect(landingChangeReads(change('pull_requests', '7'), 7, 1)).toBe(true);
    expect(landingChangeReads(change('pull_requests', '70'), 7, 1)).toBe(false);
    expect(landingChangeReads(change('task_cards', '7'), 7, 1)).toBe(false);
    expect(landingChangeReads({ workspace: 'ws', project: 1, documents: [], all: true }, 7, 1)).toBe(true);
    expect(landingChangeReads({ workspace: 'ws', project: 2, documents: [], all: true }, 7, 1)).toBe(false);
  });

  it('reads the rounds again for any document of the task', () => {
    expect(taskChangeNames(change('task_events', '7:3'), 7, 1)).toBe(true);
    expect(taskChangeNames(change('task_cards', '8'), 7, 1)).toBe(false);
    expect(taskChangeNames(change('projects', '7'), 7, 1)).toBe(false);
  });

  it('says when the branch moved since the diff was read', () => {
    const diff = { head: HEAD, nothing: null };
    const B = 'b'.repeat(40);
    expect(newerHead(diff, HEAD, HEAD)).toBeNull();
    expect(newerHead(diff, HEAD.slice(0, 7), null)).toBeNull();
    // The pull request changed to B after the diff read (it had HEAD, or none).
    expect(newerHead(diff, B, HEAD)).toBe(B);
    expect(newerHead(diff, B, null)).toBe(B);
    expect(newerHead(diff, null, HEAD)).toBeNull();
    expect(newerHead({ head: HEAD, nothing: 'landed' }, B, HEAD)).toBeNull();
    expect(newerHead(null, HEAD, null)).toBeNull();
  });

  it('says nothing when the pull request record is older than the diff', () => {
    const diff = { head: 'b'.repeat(40), nothing: null };
    // The builder pushed B: the diff shows it; the pull request still has A until the forge is read again.
    expect(newerHead(diff, HEAD, HEAD)).toBeNull();
    expect(newerHead(diff, HEAD, HEAD.slice(0, 7))).toBeNull();
    // Not known at the diff read: no notice until it is.
    expect(newerHead(diff, HEAD, undefined)).toBeNull();
  });

  it('compares commits by their full or short form', () => {
    expect(sameCommit(HEAD, HEAD.toUpperCase())).toBe(true);
    expect(sameCommit('abc', 'abcdef0')).toBe(false);
    expect(sameCommit(null, HEAD)).toBe(false);
  });
});
