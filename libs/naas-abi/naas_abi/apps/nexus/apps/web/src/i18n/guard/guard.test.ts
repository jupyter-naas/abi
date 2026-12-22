import path from 'node:path';
import { describe, expect, it } from 'vitest';
import allowlist from '../guard-allowlist.json';
import {
  auditSource,
  auditWebApp,
  isAllowed,
  isLabel,
  type AllowlistEntry,
  type Finding,
} from './audit';

/**
 * The rule of #2138 (D8): every label comes from the catalog. This test reads `src/` with the
 * TypeScript parser and fails when any file holds a hardcoded string a person reads. There is no
 * baseline: the count is zero. What is not language (brand names, technical identifiers, the
 * deliberate English listed in the README's "Known limits") is on `guard-allowlist.json`, each
 * entry with its reason.
 */

const WEB_DIR = path.resolve(__dirname, '../../..');

function describeFinding(finding: Finding): string {
  return `    ${finding.file}:${finding.line}  ${finding.kind}  "${finding.text}"`;
}

describe('i18n guard: no hardcoded label (#2138)', () => {
  const entries = allowlist as AllowlistEntry[];
  const raw = auditWebApp(WEB_DIR);
  const findings = raw.filter((finding) => !isAllowed(finding, entries));

  it('holds no hardcoded string', () => {
    const lines = findings.map(describeFinding);
    const message =
      'Put the text in messages/en.json (and fr.json) and read it with useTranslations ' +
      '(src/i18n/README.md, "Building a feature: the checklist" and "Recipe"):\n' +
      lines.join('\n');
    expect(lines, message).toEqual([]);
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
