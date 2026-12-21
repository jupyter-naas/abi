import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import allowlist from '../guard-allowlist.json';
import baseline from '../guard-baseline.json';
import {
  auditSource,
  auditWebApp,
  compareWithBaseline,
  countByFile,
  isAllowed,
  isLabel,
  type AllowlistEntry,
  type Finding,
} from './audit';

/**
 * The rule of #2138 (D8): every label comes from the catalog. This test reads `src/` with the
 * TypeScript parser and fails when a file holds more hardcoded strings than `guard-baseline.json`
 * says (a new label written in the code), or fewer (the baseline is stale: lower it).
 *
 * The baseline is written by the test, never by hand:
 *
 *   I18N_GUARD_UPDATE=1 pnpm test src/i18n
 *
 * Each migration lowers it; once every file is at zero, the baseline goes (#2155) and any
 * hardcoded string fails. What is not language (brand names, technical identifiers) is on
 * `guard-allowlist.json`, each with its reason.
 */

const WEB_DIR = path.resolve(__dirname, '../../..');
const BASELINE_PATH = path.resolve(__dirname, '../guard-baseline.json');

function describeFinding(finding: Finding): string {
  return `    ${finding.file}:${finding.line}  ${finding.kind}  "${finding.text}"`;
}

describe('i18n guard: no hardcoded label (#2138)', () => {
  const entries = allowlist as AllowlistEntry[];
  const raw = auditWebApp(WEB_DIR);
  const findings = raw.filter((finding) => !isAllowed(finding, entries));

  it('holds no more hardcoded strings than the baseline, and no fewer', () => {
    if (process.env.I18N_GUARD_UPDATE === '1') {
      fs.writeFileSync(BASELINE_PATH, `${JSON.stringify(countByFile(findings), null, 2)}\n`);
      return;
    }
    const report = compareWithBaseline(findings, baseline as Record<string, number>);
    const lines: string[] = [];
    for (const { file, count, baseline: allowed, findings: found } of report.over) {
      lines.push(
        `${file}: ${count} hardcoded strings, ${allowed} allowed. Put the new text in messages/en.json ` +
          `(and fr.json) and read it with useTranslations (src/i18n/README.md, "Migration recipe"):`,
        ...found.map(describeFinding),
      );
    }
    for (const { file, count, baseline: allowed } of report.under) {
      lines.push(
        `${file}: ${count} hardcoded strings, the baseline says ${allowed}. Lower it: I18N_GUARD_UPDATE=1 pnpm test src/i18n`,
      );
    }
    expect(lines, lines.join('\n')).toEqual([]);
  });

  it('keeps the allowlist reviewed: each entry has a reason and is still used', () => {
    const unused = entries.filter((entry) => !entry.reason?.trim() || !raw.some((f) => isAllowed(f, [entry])));
    expect(unused.map((entry) => entry.text)).toEqual([]);
  });
});

describe('i18n guard: the audit rules', () => {
  const audit = (source: string) => auditSource('src/example.tsx', source).map((f) => [f.kind, f.text]);

  it('counts what a person reads', () => {
    expect(
      audit(`
        const nav = [{ id: 'home', label: 'Home' }];
        export function A({ busy }: { busy: boolean }) {
          toast.error('Upload failed');
          if (!busy) throw new Error('Nothing to save');
          return <button aria-label="Close panel" title={busy ? 'Saving…' : 'Save'}>Save changes</button>;
        }
      `),
    ).toEqual([
      ['config-label', 'Home'],
      ['toast', 'Upload failed'],
      ['error', 'Nothing to save'],
      ['attribute', 'Close panel'],
      ['conditional', 'Saving…'],
      ['conditional', 'Save'],
      ['jsx-text', 'Save changes'],
    ]);
  });

  it('leaves out identifiers, classes, URLs and catalog reads', () => {
    expect(
      audit(`
        export function A() {
          const t = useTranslations('common');
          return <a className="flex items-center gap-2" href="https://naas.ai" aria-label={t('close')}>{t('save')}</a>;
        }
      `),
    ).toEqual([]);
    expect(
      ['flex-1 min-w-0', 'nexus-language', 'NEXUS_API', 'camelCase', '/workspace', 'shell.desktopOnly.use'].filter(isLabel),
    ).toEqual([]);
  });
});
