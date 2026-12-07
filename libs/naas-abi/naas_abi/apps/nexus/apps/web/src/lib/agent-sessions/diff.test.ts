import { describe, expect, it } from 'vitest';
import { diffCounts, fileDiff } from './diff';

describe('fileDiff', () => {
  it('counts what a change adds and removes', () => {
    const diff = fileDiff('/a.md', 'one\ntwo\nthree\n', 'one\nTWO\nthree\nfour\n');
    expect(diff.isNew).toBe(false);
    expect(diff.added).toBe(2);
    expect(diff.removed).toBe(1);
    expect(diffCounts(diff)).toBe('+2 −1');
    expect(diff.unchanged).toBe(false);
  });

  it('gives unified hunks with line numbers', () => {
    const before = Array.from({ length: 20 }, (_, i) => `line ${i + 1}`).join('\n') + '\n';
    const after = before.replace('line 2\n', 'line two\n').replace('line 18\n', 'line eighteen\n');
    const diff = fileDiff('/b.txt', before, after);
    expect(diff.hunks).toHaveLength(2);
    expect(diff.hunks[0].header).toBe('@@ -1,5 +1,5 @@');
    const removed = diff.hunks[0].lines.find((l) => l.type === 'del')!;
    const added = diff.hunks[0].lines.find((l) => l.type === 'add')!;
    expect(removed).toEqual({ type: 'del', text: 'line 2', oldNo: 2 });
    expect(added).toEqual({ type: 'add', text: 'line two', newNo: 2 });
    expect(diff.hunks[1].lines.filter((l) => l.type === 'ctx')[0]).toMatchObject({ oldNo: 15, newNo: 15 });
  });

  it('reads no old text as a new file', () => {
    const diff = fileDiff('/NEW.md', null, 'hi\nthere\n');
    expect(diff.isNew).toBe(true);
    expect(diff.added).toBe(2);
    expect(diff.removed).toBe(0);
    expect(diff.hunks[0].lines.every((l) => l.type === 'add')).toBe(true);
  });

  it('has no hunk when nothing changes', () => {
    const diff = fileDiff('/same.md', 'x\n', 'x\n');
    expect(diff.unchanged).toBe(true);
    expect(diff.hunks).toEqual([]);
    expect(diffCounts(diff)).toBe('+0 −0');
  });

  it('marks a missing newline at the end', () => {
    const diff = fileDiff('/c.md', 'a', 'b');
    expect(diff.hunks[0].lines.some((l) => l.type === 'meta')).toBe(true);
    expect(diff.added).toBe(1);
  });
});
