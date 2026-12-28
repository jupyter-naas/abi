import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const SRC = join(__dirname, '..');

// Next 16 compiles the CSS with Lightning CSS: next to a hand-written `-webkit-backdrop-filter` it
// drops `backdrop-filter`, the only one Chrome and Firefox read, and it adds Safari's by itself.
describe('backdrop-filter (#2212)', () => {
  it('is never prefixed by hand', () => {
    const sheets = readdirSync(SRC, { recursive: true, encoding: 'utf8' }).filter((file) => file.endsWith('.css'));
    expect(sheets).toContain(join('app', 'globals.css'));
    expect(sheets.filter((file) => readFileSync(join(SRC, file), 'utf8').includes('-webkit-backdrop-filter'))).toEqual([]);
  });
});
