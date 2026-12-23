import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import allowlist from './allowlist.json';
import committedBaseline from './baseline.json';
import {
  auditCode,
  auditCss,
  auditDirection,
  countByFile,
  isDirectionAllowed,
  sidedClasses,
  type DirectionAllowlistEntry,
  type DirectionFinding,
} from './audit';

/**
 * The rule of #2241 (D7, D8): layout follows the start and the end of the line, never its left and
 * its right, so one code serves both directions. This test reads `src/` and counts, per file, what is
 * still tied to a side (`audit.ts`). `baseline.json` holds what was there when the rule came in: a
 * file may go down, never up, and a file not in it holds nothing. Each area of the epic lowers its
 * files' counts; when a count goes down, write the new baseline:
 *
 *     DIRECTION_BASELINE=write pnpm test src/i18n/direction-guard
 *
 * A file whose sides are physical on purpose (a map, a canvas drawn in pixels) is on
 * `allowlist.json`, with its reason.
 */

const WEB_DIR = path.resolve(__dirname, '../../..');
const BASELINE_PATH = path.join(__dirname, 'baseline.json');

function describeFinding(finding: DirectionFinding): string {
  return `    ${finding.file}:${finding.line}  ${finding.kind}  ${finding.text}`;
}

describe('direction guard: nothing new tied to a side (#2241)', () => {
  const entries = allowlist as DirectionAllowlistEntry[];
  const raw = auditDirection(WEB_DIR);
  const findings = raw.filter((finding) => !isDirectionAllowed(finding, entries));
  const counts = countByFile(findings);
  if (process.env.DIRECTION_BASELINE === 'write') {
    fs.writeFileSync(BASELINE_PATH, `${JSON.stringify(counts, null, 2)}\n`);
  }
  const baseline: Record<string, number> =
    process.env.DIRECTION_BASELINE === 'write' ? counts : (committedBaseline as Record<string, number>);

  it('adds no side to a file', () => {
    const over = Object.entries(counts).filter(([file, count]) => count > (baseline[file] ?? 0));
    const lines = over.flatMap(([file, count]) => [
      `  ${file}: ${count}, baseline ${baseline[file] ?? 0}`,
      ...findings.filter((finding) => finding.file === file).map(describeFinding),
    ]);
    const message =
      'Use the logical class or property (ms-/me-, ps-/pe-, start-/end-, border-s/e, rounded-s/e, ' +
      'text-start/end, gap-, marginInlineStart, inset-inline-start) and Radix align="start"|"end" ' +
      `(src/i18n/README.md, "Right to left"):\n${lines.join('\n')}`;
    expect(lines, message).toEqual([]);
  });

  it('keeps the baseline down to what is left', () => {
    const stale = Object.entries(baseline)
      .filter(([file, count]) => (counts[file] ?? 0) < count)
      .map(([file, count]) => `  ${file}: ${counts[file] ?? 0}, baseline ${count}`);
    const message = `Fewer sides than the baseline: write it again (DIRECTION_BASELINE=write pnpm test src/i18n/direction-guard):\n${stale.join('\n')}`;
    expect(stale, message).toEqual([]);
  });

  it('keeps the allowlist reviewed: each entry has a reason and is still used', () => {
    const wrong = entries.filter((entry) => !entry.reason?.trim() || !raw.some((finding) => isDirectionAllowed(finding, [entry])));
    expect(wrong.map((entry) => `${entry.file} ${entry.text ?? ''}`)).toEqual([]);
  });
});

describe('direction guard: the audit rules', () => {
  const code = (source: string) => auditCode('src/example.tsx', source).map((f) => [f.kind, f.text]);

  it('counts the classes tied to a side', () => {
    expect(
      sidedClasses('flex ml-2 hover:pr-4 -left-3 md:border-l border-r-2 rounded-tl-md text-right space-x-2 !pl-[3px] translate-x-full origin-top-right'),
    ).toEqual([
      'ml-2', 'hover:pr-4', '-left-3', 'md:border-l', 'border-r-2', 'rounded-tl-md', 'text-right', 'space-x-2', '!pl-[3px]',
      'translate-x-full', 'origin-top-right',
    ]);
  });

  it('leaves out logical, symmetric, centring and deliberate classes', () => {
    expect(
      sidedClasses('ms-2 pe-4 start-0 end-3 border-s rounded-e-md text-start gap-2 mx-auto px-4 inset-x-0 left-0 right-0 pl-4 pr-4 left-1/2 -translate-x-1/2 translate-x-0 origin-center rtl:left-auto ltr:mr-2 pl-PL'),
    ).toEqual([]);
  });

  it('counts styles and Radix sides in code', () => {
    expect(
      code(`
        export function A({ x }: { x: number }) {
          return (
            <div className="pl-2" style={{ marginLeft: 4, left: x, textAlign: 'right' }}>
              <Popover side="left" />
              <Popover side={'right'} />
              <Popover side="top" />
            </div>
          );
        }
      `),
    ).toEqual([
      ['class', 'pl-2'],
      ['style', 'marginLeft'],
      ['style', 'left'],
      ['style', 'textAlign: right'],
      ['side', 'side="left"'],
      ['side', 'side="right"'],
    ]);
  });

  it('leaves out a left and a right of the same value', () => {
    expect(code(`const s = { left: 0, right: 0, marginInlineStart: 4 };`)).toEqual([]);
  });

  it('counts CSS declarations and @apply classes, comments and symmetric pairs apart', () => {
    const css = `
      /* margin-left: 2px */
      .a { margin-left: 4px; padding-inline-start: 2px; text-align: right; }
      .b { left: 0; right: 0; }
      .c { border-top-left-radius: 4px; @apply pr-2 ps-2; }
      .d { inset-inline-start: 0; float: left; }
      .e { padding: 0 4px 0 8px; margin: 0 auto; border-radius: 4px 0 0 4px; }
      .f { padding: 4px var(--space-2, 8px) 4px var(--space-2, 8px); border-radius: 4px; inset: 0 0 0 0; }
    `;
    expect(auditCss('src/a.css', css).map((f) => [f.line, f.text])).toEqual([
      [3, 'margin-left: 4px'],
      [3, 'text-align: right'],
      [5, 'border-top-left-radius: 4px'],
      [5, 'pr-2'],
      [6, 'float: left'],
      [7, 'padding: 0 4px 0 8px'],
      [7, 'border-radius: 4px 0 0 4px'],
    ]);
  });
});
