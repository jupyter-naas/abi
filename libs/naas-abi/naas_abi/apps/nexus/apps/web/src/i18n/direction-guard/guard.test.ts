import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import allowlist from './allowlist.json';
import {
  auditCode,
  auditCss,
  auditDirection,
  isDirectionAllowed,
  sidedClasses,
  type DirectionAllowlistEntry,
  type DirectionFinding,
} from './audit';

/**
 * The rule of #2241 (D7, D8): layout follows the start and the end of the line, never its left and
 * its right, so one code serves both directions. This test reads `src/` and fails on anything tied to
 * a side (`audit.ts`): there is no baseline. What is physical on purpose (a map, a canvas drawn in
 * pixels, a box placed from screen coordinates) is on `allowlist.json`, with its reason.
 */

const WEB_DIR = path.resolve(__dirname, '../../..');

function describeFinding(finding: DirectionFinding): string {
  return `  ${finding.file}:${finding.line}  ${finding.kind}  ${finding.text}`;
}

describe('direction guard: nothing tied to a side (#2241)', () => {
  const entries = allowlist as DirectionAllowlistEntry[];
  const raw = auditDirection(WEB_DIR);

  it('finds no side in the web app', () => {
    const lines = raw.filter((finding) => !isDirectionAllowed(finding, entries)).map(describeFinding);
    const message =
      'Use the logical class or property (ms-/me-, ps-/pe-, start-/end-, border-s/e, rounded-s/e, ' +
      'text-start/end, gap-, marginInlineStart, inset-inline-start) and Radix align="start"|"end" ' +
      `(src/i18n/README.md, "Right to left"):\n${lines.join('\n')}`;
    expect(lines, message).toEqual([]);
  });

  // `app/globals.css` turns each icon that points a way. A class or a rule that turns it too turns it back.
  it('turns nothing by hand', () => {
    const src = path.join(WEB_DIR, 'src');
    const byHand = readdirSync(src, { recursive: true, encoding: 'utf8' }).filter((file) => {
      const turn = file.endsWith('.tsx')
        ? /rtl:(?:-scale-x|rotate-180)/
        : file.endsWith('.css') && file !== path.join('app', 'globals.css') && /scale(?:X|3d)?\(\s*-|scale:\s*-/;
      return turn && turn.test(readFileSync(path.join(src, file), 'utf8'));
    });
    expect(byHand, 'The icon turns by itself in Arabic. For another element, use `rtl-mirror`.').toEqual([]);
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
      .g { left: 50%; transform: translate(-50%, -50%); }
      .h { left: 50%; }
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
      [9, 'left: 50%'],
    ]);
  });
});
