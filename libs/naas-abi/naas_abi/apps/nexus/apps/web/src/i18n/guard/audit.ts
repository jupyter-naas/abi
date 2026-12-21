import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';

/**
 * The epic's audit (#2138), as the guard runs it: reads `src/` with the TypeScript parser and lists
 * the strings a person reads or hears that are written in the code instead of the catalog. Counted:
 * JSX text, the attributes a person reads (`placeholder`, `title`, `aria-label`, `alt`, `label`…),
 * the `label` / `title` / `description` properties of navigation, column and option objects, the
 * messages of `toast()` and `setError()`, `Error` messages, texts chosen by a condition, and
 * sentences built from variables. Identifiers, class names, URLs and constants are not.
 */

export type FindingKind =
  | 'jsx-text'
  | 'attribute'
  | 'config-label'
  | 'toast'
  | 'message'
  | 'error'
  | 'conditional'
  | 'built-sentence';

export interface Finding {
  /** Relative to the web app (`src/components/ui/toast.tsx`). */
  file: string;
  line: number;
  kind: FindingKind;
  text: string;
}

const ATTRS = new Set([
  'placeholder', 'title', 'aria-label', 'aria-description', 'aria-placeholder', 'aria-valuetext',
  'alt', 'label', 'description', 'hint', 'tooltip', 'subtitle', 'heading', 'helperText', 'emptyText', 'emptyLabel',
  'confirmLabel', 'cancelLabel', 'message', 'caption', 'text', 'actionLabel', 'loadingText', 'emptyMessage',
]);
const PROPS = new Set([
  'label', 'title', 'description', 'placeholder', 'hint', 'tooltip', 'subtitle', 'heading',
  'emptyText', 'emptyLabel', 'confirmLabel', 'cancelLabel', 'helperText', 'shortLabel', 'caption', 'actionLabel',
]);
const CALLS = new Set([
  'toast', 'setError', 'setMessage', 'setStatus', 'setNotice', 'alert', 'confirm', 'prompt',
  'setStatusMessage', 'setErrorMessage', 'setSuccess', 'setInfo', 'setWarning', 'notify',
]);

/** Whether a string reads as words for a person, not an identifier, a class list or a URL. */
export function isLabel(value: string | null | undefined): boolean {
  if (!value) return false;
  const t = value.trim();
  if (t.length < 2 || !/[A-Za-z]{2}/.test(t)) return false;
  if (/^(https?:|mailto:|\/|\.\/|#|data:|var\(|rgb|hsl)/.test(t)) return false;
  if (/^[?&=.,;:_\-]/.test(t) || /[={}<>]/.test(t)) return false;
  if (/^[a-z0-9_.:\-/[\]@]+$/.test(t)) return false; // identifiers, keys, class names
  if (/^[A-Z0-9_]+$/.test(t)) return false; // CONSTANTS
  if (/^[a-z][a-zA-Z0-9]*$/.test(t)) return false; // camelCase
  if (/^[a-z][a-zA-Z0-9]*(\.[a-zA-Z0-9_]+)+$/.test(t)) return false; // a catalog key (`shell.desktopOnly.use`)
  if (/^([a-z0-9:\-/[\].#%()!]+\s+)+[a-z0-9:\-/[\].#%()!]+$/.test(t) && /-|:/.test(t)) return false; // tailwind classes
  return true;
}

function textOf(node: ts.Node | undefined): string | null {
  if (!node) return null;
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isTemplateExpression(node)) return [node.head.text, ...node.templateSpans.map((s) => s.literal.text)].join(' ');
  if (ts.isJsxExpression(node)) return textOf(node.expression);
  if (ts.isParenthesizedExpression(node)) return textOf(node.expression);
  return null;
}

function calleeName(expression: ts.Expression): string | null {
  if (ts.isIdentifier(expression)) return expression.text;
  if (ts.isPropertyAccessExpression(expression)) {
    const base = calleeName(expression.expression);
    return base === 'toast' ? 'toast' : expression.name.text;
  }
  return null;
}

/** The findings of one source file. */
export function auditSource(file: string, source: string): Finding[] {
  const sf = ts.createSourceFile(
    file,
    source,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );
  const findings: Finding[] = [];
  const add = (node: ts.Node, kind: FindingKind, text: string) => {
    const { line } = sf.getLineAndCharacterOfPosition(node.getStart());
    findings.push({ file, line: line + 1, kind, text: text.trim().replace(/\s+/g, ' ').slice(0, 120) });
  };
  const seen = new Set<ts.Node>();
  const visit = (n: ts.Node): void => {
    if (ts.isImportDeclaration(n) || ts.isExportDeclaration(n)) return;
    if (ts.isJsxText(n)) {
      if (isLabel(n.text)) add(n, 'jsx-text', n.text);
    } else if (ts.isJsxAttribute(n) && n.initializer) {
      if (ATTRS.has(n.name.getText(sf))) {
        const t = textOf(n.initializer);
        if (t !== null && isLabel(t)) {
          add(n, 'attribute', t);
          seen.add(n.initializer);
        }
      }
    } else if (ts.isPropertyAssignment(n) && PROPS.has(n.name.getText(sf).replace(/['"]/g, ''))) {
      const t = textOf(n.initializer);
      if (t !== null && isLabel(t)) {
        add(n, 'config-label', t);
        seen.add(n.initializer);
      }
    } else if (ts.isCallExpression(n)) {
      const name = calleeName(n.expression);
      if (name && CALLS.has(name)) {
        for (const arg of n.arguments) {
          const t = textOf(arg);
          if (t !== null && isLabel(t)) {
            add(arg, name === 'toast' ? 'toast' : 'message', t);
            seen.add(arg);
          }
        }
      }
    } else if (ts.isNewExpression(n) && ts.isIdentifier(n.expression) && /Error$/.test(n.expression.text) && n.arguments?.[0]) {
      const t = textOf(n.arguments[0]);
      if (t !== null && isLabel(t)) {
        add(n, 'error', t);
        seen.add(n.arguments[0]);
      }
    } else if (ts.isConditionalExpression(n) && !seen.has(n)) {
      for (const branch of [n.whenTrue, n.whenFalse]) {
        const t = textOf(branch);
        if (t !== null && isLabel(t) && /\s|[A-Z]/.test(t) && !seen.has(branch)) {
          add(branch, 'conditional', t);
          seen.add(branch);
        }
      }
    } else if (
      ts.isJsxExpression(n) &&
      n.expression &&
      (ts.isStringLiteral(n.expression) || ts.isTemplateExpression(n.expression) || ts.isNoSubstitutionTemplateLiteral(n.expression)) &&
      !seen.has(n) &&
      !seen.has(n.expression) &&
      ts.isJsxElement(n.parent)
    ) {
      const t = textOf(n.expression);
      if (t !== null && isLabel(t)) add(n, ts.isTemplateExpression(n.expression) ? 'built-sentence' : 'jsx-text', t);
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
  return findings;
}

/**
 * What the guard reads: every `.ts` / `.tsx` under `src/`, except tests, declarations, and the test
 * helpers (`src/lib/testing/`, `*.testkit.ts`), which no person reads.
 */
export function guardedFiles(webDir: string): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const rel = path.relative(webDir, full).split(path.sep).join('/');
      if (entry.isDirectory()) {
        if (entry.name === 'node_modules' || entry.name === '__tests__' || rel === 'src/lib/testing') continue;
        walk(full);
      } else if (
        /\.(ts|tsx)$/.test(entry.name) &&
        !/\.(test|spec)\.tsx?$/.test(entry.name) &&
        !/\.testkit\.tsx?$/.test(entry.name) &&
        !entry.name.endsWith('.d.ts')
      ) {
        out.push(rel);
      }
    }
  };
  walk(path.join(webDir, 'src'));
  return out.sort();
}

/** An entry of `guard-allowlist.json`: a text that is not language, and why. */
export interface AllowlistEntry {
  text: string;
  reason: string;
  /** Only in this file (relative to the web app); else anywhere. */
  file?: string;
}

export function isAllowed(finding: Finding, allowlist: readonly AllowlistEntry[]): boolean {
  return allowlist.some((entry) => entry.text === finding.text && (!entry.file || entry.file === finding.file));
}

/** Every finding of `src/`, the allowlist applied. */
export function auditWebApp(webDir: string, allowlist: readonly AllowlistEntry[] = []): Finding[] {
  const findings: Finding[] = [];
  for (const file of guardedFiles(webDir)) {
    const source = fs.readFileSync(path.join(webDir, file), 'utf8');
    for (const finding of auditSource(file, source)) {
      if (!isAllowed(finding, allowlist)) findings.push(finding);
    }
  }
  return findings;
}

export function countByFile(findings: readonly Finding[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const finding of findings) counts[finding.file] = (counts[finding.file] ?? 0) + 1;
  return Object.fromEntries(Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)));
}

export interface GuardReport {
  /** Files holding more hardcoded strings than their baseline: each with its findings. */
  over: { file: string; count: number; baseline: number; findings: Finding[] }[];
  /** Files holding fewer: the baseline is stale and must be lowered. */
  under: { file: string; count: number; baseline: number }[];
}

/** The files over or under their baseline (a file the baseline does not name has 0). */
export function compareWithBaseline(findings: readonly Finding[], baseline: Record<string, number>): GuardReport {
  const counts = countByFile(findings);
  const report: GuardReport = { over: [], under: [] };
  for (const file of new Set([...Object.keys(counts), ...Object.keys(baseline)])) {
    const count = counts[file] ?? 0;
    const allowed = baseline[file] ?? 0;
    if (count > allowed) {
      report.over.push({ file, count, baseline: allowed, findings: findings.filter((f) => f.file === file) });
    } else if (count < allowed) {
      report.under.push({ file, count, baseline: allowed });
    }
  }
  report.over.sort((a, b) => a.file.localeCompare(b.file));
  report.under.sort((a, b) => a.file.localeCompare(b.file));
  return report;
}
