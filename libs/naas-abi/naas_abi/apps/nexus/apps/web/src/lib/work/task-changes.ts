/**
 * A pure model of the task panel's Changes tab: the unified diff of each file, the lines a
 * person selects (one line or a range, on the new or the old side), the comments they write as
 * a draft in the browser, where the comments of earlier rounds go, and the round choice. No
 * React; the tab reads it.
 */
import { msg, translate, type Message } from '@/i18n/message';
import { columnOf } from './board-model';
import { TASK_COLLECTIONS } from './changes';
import type {
  BoardChange,
  ChangedFile,
  LineComment,
  Round,
  SendBackInput,
  TaskDiff,
  WorkflowDefinition,
} from './types';
import { may } from './types';

// -- limits (the work service's own, checked again here before a send) -------------------

/** The most comments one note holds. */
export const MAX_COMMENTS = 100;
/** The most lines one comment covers. */
export const MAX_COMMENT_LINES = 500;
/** The most characters of one comment's text, and of the lines it quotes. */
export const MAX_COMMENT_CHARS = 20_000;
/** A file's diff with more rows than this starts folded. */
export const FOLD_ROWS = 400;

// -- the diff ------------------------------------------------------------------------------

export type DiffSide = 'new' | 'old';

/** A line of a hunk: kept (`context`), added, removed, or the "No newline at end of file" mark. */
export interface DiffRow {
  kind: 'context' | 'add' | 'del' | 'mark';
  /** Its number in the old file (the base), or null for an added line. */
  old: number | null;
  /** Its number in the new file (the branch), or null for a removed line. */
  new: number | null;
  text: string;
}

export interface Hunk {
  /** The `@@ -a,b +c,d @@ ...` line. */
  header: string;
  rows: DiffRow[];
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

/**
 * The hunks of a file's unified diff (the forge's `patch`). Lines before the first `@@` (a
 * `diff --git` head) are skipped; an empty line inside a hunk is a kept empty line.
 */
export function parsePatch(patch: string): Hunk[] {
  const hunks: Hunk[] = [];
  let hunk: Hunk | null = null;
  let oldLine = 0;
  let newLine = 0;
  const lines = patch.replace(/\r\n/g, '\n').split('\n');
  if (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
  for (const line of lines) {
    const head = HUNK.exec(line);
    if (head) {
      hunk = { header: line, rows: [] };
      hunks.push(hunk);
      oldLine = Number(head[1]);
      newLine = Number(head[3]);
      continue;
    }
    if (!hunk) continue;
    const mark = line.charAt(0);
    const text = line.slice(1);
    if (mark === '+') hunk.rows.push({ kind: 'add', old: null, new: newLine++, text });
    else if (mark === '-') hunk.rows.push({ kind: 'del', old: oldLine++, new: null, text });
    else if (mark === '\\') hunk.rows.push({ kind: 'mark', old: null, new: null, text: line });
    else hunk.rows.push({ kind: 'context', old: oldLine++, new: newLine++, text: mark === ' ' ? text : line });
  }
  return hunks;
}

/** The number of a row on `side`, or null when the row has no line there. */
export function lineOn(row: DiffRow, side: DiffSide): number | null {
  return side === 'new' ? row.new : row.old;
}

/** Rows that a file's diff shows (its hunks' rows and their head lines). */
export function rowCount(hunks: readonly Hunk[]): number {
  return hunks.reduce((sum, hunk) => sum + hunk.rows.length + 1, 0);
}

/** What a file shows in place of a diff: null when it has one. */
export function fileWithoutDiff(file: ChangedFile): string | null {
  if (file.too_large) return translate(msg('work.changes.tooLarge'));
  if (file.binary) return translate(msg('work.changes.binary'));
  if (file.patch === null) return translate(msg('work.changes.noDiff'));
  if (file.patch.trim() === '') return translate(msg('work.changes.noLine'));
  return null;
}

const STATUS_LABELS: Record<string, Message> = {
  added: msg('work.changes.status.added'),
  modified: msg('work.changes.status.changed'),
  changed: msg('work.changes.status.changed'),
  removed: msg('work.changes.status.removed'),
  deleted: msg('work.changes.status.removed'),
  renamed: msg('work.changes.status.renamed'),
  copied: msg('work.changes.status.copied'),
};

export function fileStatusLabel(status: string): string {
  const label = STATUS_LABELS[status];
  if (label) return translate(label);
  return status ? status.charAt(0).toUpperCase() + status.slice(1) : translate(msg('work.changes.status.changed'));
}

/** The additions and deletions of all the files. */
export function totals(files: readonly ChangedFile[]): { additions: number; deletions: number } {
  return files.reduce(
    (sum, file) => ({ additions: sum.additions + file.additions, deletions: sum.deletions + file.deletions }),
    { additions: 0, deletions: 0 },
  );
}

// -- commits ---------------------------------------------------------------------------------

/** The first 7 characters of a commit. */
export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : '';
}

/** Whether two commit ids name the same commit (one may be the short form of the other). */
export function sameCommit(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return false;
  const x = a.toLowerCase();
  const y = b.toLowerCase();
  if (Math.min(x.length, y.length) < 7) return x === y;
  return x.startsWith(y) || y.startsWith(x);
}

// -- selecting lines -----------------------------------------------------------------------

/** One line of a file's diff, as a click names it. */
export interface LinePoint {
  path: string;
  side: DiffSide;
  /** The index of its hunk in the file. */
  hunk: number;
  line: number;
}

/**
 * The selected lines: `start` to `end` on `side` of one hunk of `path`. `anchor` is the line
 * the selection started from: a range click extends from it.
 */
export interface LineSelection {
  path: string;
  side: DiffSide;
  hunk: number;
  anchor: number;
  start: number;
  end: number;
}

/**
 * The selection after a click on `point`. With `extend` (Shift), a click on the same side of the
 * same hunk makes a range from the anchor; any other click selects its one line. A range does
 * not leave its hunk: the lines between two hunks are not in the diff.
 */
export function selectLine(current: LineSelection | null, point: LinePoint, extend: boolean): LineSelection {
  if (
    extend &&
    current &&
    current.path === point.path &&
    current.side === point.side &&
    current.hunk === point.hunk
  ) {
    return {
      ...current,
      start: Math.min(current.anchor, point.line),
      end: Math.max(current.anchor, point.line),
    };
  }
  return { path: point.path, side: point.side, hunk: point.hunk, anchor: point.line, start: point.line, end: point.line };
}

/** Whether a row of `hunk` is in the selection. */
export function isSelected(selection: LineSelection | null, path: string, hunk: number, row: DiffRow): boolean {
  if (!selection || selection.path !== path || selection.hunk !== hunk) return false;
  const line = lineOn(row, selection.side);
  return line !== null && line >= selection.start && line <= selection.end;
}

/** The lines a comment on the selection covers, and the text they quote (one text line for each). */
export interface Anchor {
  path: string;
  side: DiffSide;
  line: number;
  end_line: number;
  text: string;
}

/**
 * The anchor of the selected lines, or why a comment cannot go there: every line of the range
 * must be on its side of the hunk, and a comment covers at most 500 lines.
 */
export function anchorOf(hunks: readonly Hunk[], selection: LineSelection): Anchor | { refusal: string } {
  const size = selection.end - selection.start + 1;
  if (size > MAX_COMMENT_LINES) return { refusal: translate(msg('work.changes.comment.tooManyLines', { max: MAX_COMMENT_LINES, count: size })) };
  const hunk = hunks[selection.hunk];
  if (!hunk) return { refusal: translate(msg('work.changes.comment.notInDiff')) };
  const texts = new Map<number, string>();
  for (const row of hunk.rows) {
    const line = lineOn(row, selection.side);
    if (line !== null && line >= selection.start && line <= selection.end) texts.set(line, row.text);
  }
  if (texts.size !== size) return { refusal: translate(msg('work.changes.comment.someNotInDiff')) };
  const text = Array.from({ length: size }, (_, i) => texts.get(selection.start + i) ?? '').join('\n');
  if (text.length > MAX_COMMENT_CHARS) return { refusal: translate(msg('work.changes.comment.tooLong', { max: MAX_COMMENT_CHARS })) };
  return { path: selection.path, side: selection.side, line: selection.start, end_line: selection.end, text };
}

/** "src/a.py:12", "src/a.py:12-14", with "(old)" for the old side. */
export function anchorLabel(comment: Pick<LineComment, 'path' | 'side' | 'line' | 'end_line'>): string {
  const end = comment.end_line ?? comment.line;
  const lines = end > comment.line ? `${comment.line}-${end}` : `${comment.line}`;
  return `${comment.path}:${lines}${comment.side === 'old' ? ` ${translate(msg('work.changes.renamedOld'))}` : ''}`;
}

// -- where comments show in the diff -------------------------------------------------------

/** The row of a file's diff that a comment shows under: its hunk and the row's index in it. */
export function rowKey(hunk: number, row: number): string {
  return `${hunk}:${row}`;
}

/**
 * Where each comment shows in a file's diff: under the row of its last line, when it was made on
 * the diff's head (`head`), on this file, and every line it covers is on its side of one hunk.
 * On the old side only when the diff is the whole diff (`oldSide`): the old side of a diff since
 * a round is that round's head, not the base. A comment that does not show here shows in the
 * list only.
 */
export function placeComments<C extends LineComment>(
  path: string,
  hunks: readonly Hunk[],
  comments: readonly C[],
  head: string | null,
  oldSide: boolean,
): Map<string, C[]> {
  const placed = new Map<string, C[]>();
  for (const comment of comments) {
    if (comment.path !== path || !sameCommit(comment.commit, head)) continue;
    const side: DiffSide = comment.side === 'old' ? 'old' : 'new';
    if (side === 'old' && !oldSide) continue;
    const end = comment.end_line ?? comment.line;
    for (let h = 0; h < hunks.length; h += 1) {
      const rows = hunks[h].rows;
      let found = 0;
      let last = -1;
      rows.forEach((row, index) => {
        const line = lineOn(row, side);
        if (line !== null && line >= comment.line && line <= end) {
          found += 1;
          if (line === end) last = index;
        }
      });
      if (last >= 0 && found === end - comment.line + 1) {
        const key = rowKey(h, last);
        placed.set(key, [...(placed.get(key) ?? []), comment]);
        break;
      }
    }
  }
  return placed;
}

// -- draft comments ------------------------------------------------------------------------

export interface DraftComment extends LineComment {
  /** The draft's own id in the browser. */
  id: string;
}

/**
 * What a person writes before they send the task back: the note's text and the line comments,
 * kept in the browser until sent. `key` is the idempotency key of a send that may have reached
 * the API: a send again with the same drafts reuses it, so it writes one note only.
 */
export interface Drafts {
  body: string;
  comments: DraftComment[];
  key: string | null;
}

export const NO_DRAFTS: Drafts = { body: '', comments: [], key: null };

export interface DraftStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

/** Where a task's drafts are kept in the browser. */
export function draftsKey(workspaceId: string, taskId: number): string {
  return `work.review-drafts.${workspaceId}.${taskId}`;
}

function isComment(value: unknown): value is DraftComment {
  if (!value || typeof value !== 'object') return false;
  const c = value as Record<string, unknown>;
  return (
    typeof c.id === 'string' &&
    typeof c.path === 'string' &&
    (c.side === 'new' || c.side === 'old') &&
    Number.isInteger(c.line) &&
    (c.end_line === null || Number.isInteger(c.end_line)) &&
    typeof c.commit === 'string' &&
    typeof c.text === 'string' &&
    typeof c.body === 'string'
  );
}

/** The drafts kept for a task, or none: anything not of their shape is dropped. */
export function readDrafts(storage: DraftStorage | null, key: string): Drafts {
  if (!storage) return NO_DRAFTS;
  let value: unknown;
  try {
    const text = storage.getItem(key);
    if (!text) return NO_DRAFTS;
    value = JSON.parse(text);
  } catch {
    return NO_DRAFTS;
  }
  if (!value || typeof value !== 'object') return NO_DRAFTS;
  const v = value as Record<string, unknown>;
  return {
    body: typeof v.body === 'string' ? v.body : '',
    comments: Array.isArray(v.comments) ? v.comments.filter(isComment) : [],
    key: typeof v.key === 'string' ? v.key : null,
  };
}

/** Keep the drafts; empty drafts remove the entry. A full or refused storage loses nothing in the page. */
export function writeDrafts(storage: DraftStorage | null, key: string, drafts: Drafts): void {
  if (!storage) return;
  try {
    if (hasDrafts(drafts)) storage.setItem(key, JSON.stringify(drafts));
    else storage.removeItem(key);
  } catch {
    // The drafts stay in the page.
  }
}

export function hasDrafts(drafts: Drafts): boolean {
  return drafts.body.trim() !== '' || drafts.comments.length > 0;
}

/** A change of the drafts is a new send: its key goes. */
export function addDraft(drafts: Drafts, anchor: Anchor, commit: string, body: string, id: string): Drafts {
  const comment: DraftComment = { id, ...anchor, commit, body: body.trim() };
  return { ...drafts, comments: [...drafts.comments, comment], key: null };
}

export function editDraft(drafts: Drafts, id: string, body: string): Drafts {
  return { ...drafts, comments: drafts.comments.map((c) => (c.id === id ? { ...c, body: body.trim() } : c)), key: null };
}

export function removeDraft(drafts: Drafts, id: string): Drafts {
  return { ...drafts, comments: drafts.comments.filter((c) => c.id !== id), key: null };
}

export function setDraftBody(drafts: Drafts, body: string): Drafts {
  return drafts.body === body ? drafts : { ...drafts, body, key: null };
}

/** The drafts, sorted as the diff shows them: by path, then side (new first), then line. */
export function draftsInOrder<C extends LineComment>(comments: readonly C[]): C[] {
  return [...comments].sort(
    (a, b) =>
      a.path.localeCompare(b.path) ||
      (a.side === b.side ? 0 : a.side === 'new' ? -1 : 1) ||
      a.line - b.line ||
      (a.end_line ?? a.line) - (b.end_line ?? b.line),
  );
}

/** Why the drafts cannot be sent, or null: there must be a text or a comment, each comment with a text. */
export function sendRefusal(drafts: Drafts): string | null {
  if (!hasDrafts(drafts)) return translate(msg('work.changes.round.empty'));
  if (drafts.comments.length > MAX_COMMENTS) {
    return translate(msg('work.changes.round.tooMany', { max: MAX_COMMENTS, count: drafts.comments.length }));
  }
  const empty = drafts.comments.find((c) => !c.body.trim());
  if (empty) return translate(msg('work.changes.round.noText', { place: anchorLabel(empty) }));
  const long = drafts.comments.find((c) => c.body.length > MAX_COMMENT_CHARS);
  if (long) return translate(msg('work.changes.round.tooLong', { place: anchorLabel(long), max: MAX_COMMENT_CHARS }));
  return null;
}

/** The send-back's body: the note's text, the comments in the diff's order, and the drafts' key. */
export function sendBackInput(drafts: Drafts, key: string): SendBackInput {
  return {
    body: drafts.body.trim(),
    comments: draftsInOrder(drafts.comments).map(({ path, side, line, end_line, commit, text, body }) => ({
      path,
      side,
      line,
      end_line: end_line ?? line,
      commit,
      text,
      body,
    })),
    idempotency_key: key,
  };
}

/**
 * The drafts after the send of `sent` went through: what it sent goes. A comment added or
 * changed, or a note changed, while the send was on its way was not sent: it stays, with no key
 * (it is the next round's).
 */
export function afterSend(current: Drafts, sent: Drafts): Drafts {
  const sentBodies = new Map(sent.comments.map((comment) => [comment.id, comment.body]));
  const comments = current.comments.filter((comment) => sentBodies.get(comment.id) !== comment.body);
  const body = current.body === sent.body ? '' : current.body;
  return { body, comments, key: null };
}

/** The column a send-back moves the task to: the first whose agent builds. */
export function buildColumn(definition: WorkflowDefinition | null | undefined): string | null {
  return definition?.columns.find((column) => column.agents.some((agent) => agent.role === 'builds'))?.id ?? null;
}

/**
 * Whether the caller may send the task back from `stage`: `AddNote` and `MoveTask`, and the task
 * is in a column after its build column that is not final (the work service's rule).
 */
export function canSendBack(
  allowed: readonly string[] | null | undefined,
  definition: WorkflowDefinition | null | undefined,
  stage: string,
): boolean {
  if (!may(allowed, 'AddNote') || !may(allowed, 'MoveTask') || !definition) return false;
  const build = buildColumn(definition);
  if (build === null) return false;
  const index = definition.columns.findIndex((column) => column.id === stage);
  const buildIndex = definition.columns.findIndex((column) => column.id === build);
  return index > buildIndex && !columnOf(definition, stage)?.final;
}

// -- rounds ----------------------------------------------------------------------------------

export interface RoundChoice {
  /** null: all the changes. */
  since: number | null;
  label: string;
}

/** "All changes", then "Since round N" for each round with a head, the newest first. */
export function roundChoices(rounds: readonly Round[]): RoundChoice[] {
  const since = [...rounds]
    .filter((round) => round.head !== null)
    .sort((a, b) => b.number - a.number)
    .map((round) => ({ since: round.number, label: translate(msg('work.changes.round.since', { number: round.number })) }));
  return [{ since: null, label: translate(msg('work.changes.round.all')) }, ...since];
}

/** The chosen round, kept only while the rounds still offer it. */
export function keptSince(since: number | null, rounds: readonly Round[] | null): number | null {
  if (since === null || rounds === null) return since;
  return rounds.some((round) => round.number === since && round.head !== null) ? since : null;
}

/** Each earlier round's comments, with the round they came from. */
export interface RoundComment extends LineComment {
  round: number;
}

export function roundComments(rounds: readonly Round[]): RoundComment[] {
  return rounds.flatMap((round) => (round.note?.comments ?? []).map((comment) => ({ ...comment, round: round.number })));
}

/** Rounds, newest first. */
export function roundsInOrder(rounds: readonly Round[]): Round[] {
  return [...rounds].sort((a, b) => b.number - a.number);
}

// -- live --------------------------------------------------------------------------------------

/** A document of a task's landing or pull request. */
const LANDING_COLLECTIONS: ReadonlySet<string> = new Set(['task_landings', 'pull_requests']);

function namesTask(id: string, taskId: number): boolean {
  return id === String(taskId) || id.startsWith(`${taskId}:`);
}

/** Whether a change asks for the task's landing and pull request again (or its whole project changed). */
export function landingChangeReads(change: BoardChange, taskId: number, projectId: number | null): boolean {
  if (change.all && projectId !== null && change.project === projectId) return true;
  return change.documents.some((d) => LANDING_COLLECTIONS.has(d.collection) && namesTask(d.id, taskId));
}

/** Whether a change names one of the task's documents (its notes and moves: the rounds read again). */
export function taskChangeNames(change: BoardChange, taskId: number, projectId: number | null): boolean {
  if (change.all && projectId !== null && change.project === projectId) return true;
  return change.documents.some((d) => TASK_COLLECTIONS.has(d.collection) && namesTask(d.id, taskId));
}

/**
 * The branch's head now, when it moved after the diff was read: the pull request's head commit,
 * as the forge last answered, when it is not the diff's head and it changed after the diff read.
 *
 * `seen` is the pull request's head when the diff was read (null: it had none; undefined: the tab
 * did not know it yet). The diff reads the branch live, and the pull request record only as often
 * as the forge is read: a record that still has the head it had at the diff read is older than
 * the diff, not newer. null when the diff is the head's, or when no newer head is known.
 */
export function newerHead(
  diff: Pick<TaskDiff, 'head' | 'nothing'> | null,
  head: string | null | undefined,
  seen: string | null | undefined,
): string | null {
  if (!diff || !diff.head || diff.nothing || !head || seen === undefined) return null;
  if (sameCommit(diff.head, head)) return null;
  if (seen !== null && sameCommit(seen, head)) return null;
  return head;
}
