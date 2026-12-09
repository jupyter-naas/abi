/**
 * A file change of an agent (a `diff` event) as unified hunks, with jsdiff's
 * `structuredPatch`. No old text: the file is new.
 */
import { structuredPatch } from 'diff';

export type DiffLineType = 'add' | 'del' | 'ctx' | 'meta';

export interface DiffLine {
  type: DiffLineType;
  text: string;
  /** Line number in the old file (`del`, `ctx`). */
  oldNo?: number;
  /** Line number in the new file (`add`, `ctx`). */
  newNo?: number;
}

export interface DiffHunk {
  header: string;
  lines: DiffLine[];
}

export interface FileDiff {
  path: string;
  isNew: boolean;
  added: number;
  removed: number;
  hunks: DiffHunk[];
  /** The old and the new text are the same. */
  unchanged: boolean;
  /** Lines of every hunk, headers not counted. */
  lineCount: number;
}

export const DIFF_CONTEXT_LINES = 3;

export function fileDiff(path: string, oldText: string | null | undefined, newText: string | null | undefined): FileDiff {
  const before = oldText ?? '';
  const after = newText ?? '';
  const isNew = oldText === null || oldText === undefined;
  const patch = structuredPatch(path, path, before, after, undefined, undefined, { context: DIFF_CONTEXT_LINES });
  let added = 0;
  let removed = 0;
  let lineCount = 0;
  const hunks: DiffHunk[] = patch.hunks.map((hunk) => {
    let oldNo = hunk.oldStart;
    let newNo = hunk.newStart;
    const lines: DiffLine[] = hunk.lines.map((raw) => {
      const mark = raw[0];
      const text = raw.slice(1);
      if (mark === '+') {
        added += 1;
        return { type: 'add', text, newNo: newNo++ };
      }
      if (mark === '-') {
        removed += 1;
        return { type: 'del', text, oldNo: oldNo++ };
      }
      if (mark === '\\') return { type: 'meta', text: raw.slice(2) };
      return { type: 'ctx', text, oldNo: oldNo++, newNo: newNo++ };
    });
    lineCount += lines.length;
    return {
      header: `@@ -${hunk.oldStart},${hunk.oldLines} +${hunk.newStart},${hunk.newLines} @@`,
      lines,
    };
  });
  return { path, isNew, added, removed, hunks, unchanged: hunks.length === 0, lineCount };
}

/** "+3 −1": what the change adds and removes. */
export function diffCounts(diff: Pick<FileDiff, 'added' | 'removed'>): string {
  return `+${diff.added} −${diff.removed}`;
}
