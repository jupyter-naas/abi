import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import { guardedFiles, textOf } from '../guard/audit';

/**
 * The right-to-left guard's audit (#2241, D7 and D8): what in `src/` is tied to a side of the screen
 * instead of to the start or the end of the line, and so does not mirror when the page reads right to
 * left. Counted:
 *
 * - `class`: a Tailwind class (`ml-2`, `pr-4`, `left-0`, `border-l`, `rounded-r-md`, `text-left`,
 *   `space-x-2`, `translate-x-full`, `origin-left`…), in any string of a `.ts` / `.tsx` file or in an `@apply`. A pair that is the same
 *   on both sides (`left-0 right-0`, `pl-4 pr-4`) is symmetric and not counted, nor is `left-1/2`
 *   (centring), nor a class under `ltr:` or `rtl:`, which says its side on purpose;
 * - `style`: a style property in code (`marginLeft`, `paddingRight`, `left`, `borderLeft…`,
 *   `textAlign: 'left'`), apart from a `left` and a `right` of the same value in one object, and from
 *   a box (`left`, `right`, `top` and `bottom` together: bounds, a rectangle);
 * - `css`: a declaration of a `.css` file (`margin-left`, `padding-right`, `left`, `border-left…`,
 *   `text-align: left`, `float: right`), with the same symmetric exception within a rule, and a
 *   shorthand that gives the left and the right different values (`padding: 4px 10px 4px 30px`,
 *   `border-radius: 4px 0 0 4px`);
 * - `side`: a Radix `side="left" | "right"`, which Radix does not mirror (its `align="start"` is).
 *
 * Icons that point a way are not counted: one rule of `app/globals.css` turns them all, by lucide's
 * own class names.
 *
 * Its logical counterpart is the fix: `ms-`/`me-`, `ps-`/`pe-`, `start-`/`end-`, `border-s`/`border-e`,
 * `rounded-s`/`rounded-e`, `text-start`/`text-end`, `gap-`, `marginInlineStart`, `inset-inline-start`.
 */

export type DirectionFindingKind = 'class' | 'style' | 'css' | 'side';

export interface DirectionFinding {
  /** Relative to the web app (`src/components/ui/menu.tsx`). */
  file: string;
  line: number;
  kind: DirectionFindingKind;
  text: string;
}

// --- Tailwind classes ---------------------------------------------------------------------------

const SPACE = String.raw`(?:\d+(?:\.\d+)?|px|auto|full|\d+\/\d+|\[[^\]\s]+\])`;
const RADIUS = String.raw`(?:none|sm|md|lg|xl|2xl|3xl|full|\[[^\]\s]+\])`;

/** A class tied to a side, its variants (`hover:`, `md:`) and `!` taken off. */
const SIDED_CLASS = new RegExp(
  '^-?(?:' +
    [
      `(?:scroll-)?[mp][lr]-${SPACE}`,
      `(?:left|right)-${SPACE}`,
      String.raw`border-[lr](?:-[^\s]+)?`,
      `rounded-(?:[lr]|[tb][lr])(?:-${RADIUS})?`,
      'text-(?:left|right)',
      '(?:float|clear)-(?:left|right)',
      String.raw`(?:space|divide)-x(?:-[^\s]+)?`,
      'bg-gradient-to-(?:[lr]|[tb][lr])',
      `translate-x-${SPACE}`,
      'origin-(?:top-|bottom-)?(?:left|right)',
    ].join('|') +
    ')$',
);

/** A centring class (`left-1/2` with `-translate-x-1/2`), or no move at all: the same in both directions. */
const CENTRING = /^-?(?:(?:left|right|translate-x)-1\/2|translate-x-0)$/;

/** The class of the other side: `ml-2` ↔ `mr-2`, `left-0` ↔ `right-0`, `rounded-tl-md` ↔ `rounded-tr-md`. */
function otherSide(core: string): string {
  return core
    .replace(/\bleft\b|\bright\b/, (side) => (side === 'left' ? 'right' : 'left'))
    .replace(/^(-?(?:scroll-)?[mp])([lr])-/, (_, head: string, side: string) => `${head}${side === 'l' ? 'r' : 'l'}-`)
    .replace(/^(border-)([lr])\b/, (_, head: string, side: string) => `${head}${side === 'l' ? 'r' : 'l'}`)
    .replace(/^(rounded-[tb]?)([lr])\b/, (_, head: string, side: string) => `${head}${side === 'l' ? 'r' : 'l'}`);
}

/** Classes with no mirrored twin in the same list to make them symmetric. */
const UNPAIRED = /^-?(?:(?:space|divide)-x|text-|(?:float|clear)-|bg-gradient|translate-x-|origin-)/;

/** The sided classes of a class list, symmetric pairs and `ltr:` / `rtl:` classes left out. */
export function sidedClasses(value: string): string[] {
  const parsed = value
    .split(/\s+/)
    .filter(Boolean)
    .map((token) => {
      const parts = token.split(':');
      const core = parts[parts.length - 1].replace(/^!/, '');
      const variants = parts.slice(0, -1);
      return { token, core, variant: variants.join(':'), directional: variants.some((v) => v === 'ltr' || v === 'rtl') };
    });
  const present = new Set(parsed.map(({ variant, core }) => `${variant}|${core}`));
  return parsed
    .filter(({ core, directional }) => !directional && SIDED_CLASS.test(core) && !CENTRING.test(core))
    .filter(({ core, variant }) => UNPAIRED.test(core) || !present.has(`${variant}|${otherSide(core)}`))
    .map(({ token }) => token);
}

// --- Styles in code -----------------------------------------------------------------------------

/** Style properties tied to a side. `left` and `right` are counted when they place something. */
const SIDED_STYLE = new Set([
  'left', 'right', 'marginLeft', 'marginRight', 'paddingLeft', 'paddingRight', 'borderLeft', 'borderRight',
  'borderLeftWidth', 'borderRightWidth', 'borderLeftColor', 'borderRightColor', 'borderLeftStyle',
  'borderRightStyle', 'borderTopLeftRadius', 'borderTopRightRadius', 'borderBottomLeftRadius',
  'borderBottomRightRadius', 'scrollMarginLeft', 'scrollMarginRight', 'scrollPaddingLeft', 'scrollPaddingRight',
]);
const SIDED_VALUE_STYLE = new Set(['textAlign', 'float', 'clear']);

// --- Code files ---------------------------------------------------------------------------------

/** The text of a string or a template literal itself (a JSX expression is visited for its own literal). */
function literalText(node: ts.Node): string | null {
  return ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node) || ts.isTemplateExpression(node) ? textOf(node) : null;
}

function propertyName(name: ts.PropertyName | undefined, sf: ts.SourceFile): string | null {
  if (!name) return null;
  if (ts.isIdentifier(name) || ts.isStringLiteral(name)) return name.text;
  if (ts.isComputedPropertyName(name)) return null;
  return name.getText(sf);
}

/** The findings of one `.ts` / `.tsx` file. */
export function auditCode(file: string, source: string): DirectionFinding[] {
  const sf = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const findings: DirectionFinding[] = [];
  const add = (node: ts.Node, kind: DirectionFindingKind, text: string) => {
    findings.push({ file, line: sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1, kind, text });
  };


  const visit = (node: ts.Node): void => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;

    const text = literalText(node);
    if (text) for (const token of sidedClasses(text)) add(node, 'class', token);

    if (ts.isObjectLiteralExpression(node)) {
      const sides = new Map<string, string>();
      for (const property of node.properties) {
        const name = ts.isPropertyAssignment(property) ? propertyName(property.name, sf) : null;
        if (name === 'left' || name === 'right') sides.set(name, (property as ts.PropertyAssignment).initializer.getText(sf));
      }
      const names = new Set(node.properties.map((property) => propertyName(property.name, sf)));
      // A box (`{ left, right, top, bottom }`: bounds, a rectangle) places nothing; nor does the same value on both sides.
      const symmetric =
        sides.size === 2 && (sides.get('left') === sides.get('right') || (names.has('top') && names.has('bottom')));
      for (const property of node.properties) {
        const name = ts.isPropertyAssignment(property) || ts.isShorthandPropertyAssignment(property) ? propertyName(property.name, sf) : null;
        if (!name) continue;
        if (SIDED_STYLE.has(name) && !(symmetric && (name === 'left' || name === 'right'))) {
          add(property, 'style', name);
        } else if (SIDED_VALUE_STYLE.has(name) && ts.isPropertyAssignment(property)) {
          const value = textOf(property.initializer);
          if (value === 'left' || value === 'right') add(property, 'style', `${name}: ${value}`);
        }
      }
    }

    if (ts.isJsxAttribute(node) && node.name.getText(sf) === 'side' && node.initializer) {
      const value = textOf(node.initializer);
      if (value === 'left' || value === 'right') add(node, 'side', `side="${value}"`);
    }


    ts.forEachChild(node, visit);
  };
  visit(sf);
  return findings;
}

// --- CSS files ----------------------------------------------------------------------------------

const SIDED_DECLARATION =
  /^(?:margin|padding|scroll-margin|scroll-padding)-(?:left|right)$|^(?:left|right)$|^border-(?:left|right)(?:-(?:width|color|style))?$|^border-(?:top|bottom)-(?:left|right)-radius$/;

/** A value's parts at the top level (`var(--a, 0px) 4px` → two parts). */
function valueParts(value: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = '';
  for (const char of value.replace(/\s*!important$/, '')) {
    if (char === '(') depth += 1;
    if (char === ')') depth -= 1;
    if (/\s/.test(char) && depth === 0) {
      if (current) parts.push(current);
      current = '';
    } else current += char;
  }
  if (current) parts.push(current);
  return parts;
}

/** Box shorthands whose second (right) and fourth (left) values differ: `padding: 4px 10px 4px 30px`. */
const BOX_SHORTHAND = /^(?:margin|padding|inset|scroll-margin|scroll-padding|border-width)$/;

/** Whether a shorthand gives the left and the right different values (a box, or `border-radius`'s corners). */
function sidedShorthand(property: string, value: string): boolean {
  if (BOX_SHORTHAND.test(property)) {
    const parts = valueParts(value);
    return parts.length === 4 && parts[1] !== parts[3];
  }
  if (property === 'border-radius') {
    const [tl, tr = tl, br = tl, bl = tr] = valueParts(value.split('/')[0]);
    return tl !== tr || br !== bl;
  }
  return false;
}

/** The findings of one `.css` file: declarations, and `@apply` classes. Comments are left out. */
export function auditCss(file: string, source: string): DirectionFinding[] {
  const findings: DirectionFinding[] = [];
  const text = source.replace(/\/\*[\s\S]*?\*\//g, (comment) => comment.replace(/[^\n]/g, ' '));
  const lineOf = (index: number) => text.slice(0, index).split('\n').length;
  const blocks = /\{([^{}]*)\}/g;
  for (let match = blocks.exec(text); match; match = blocks.exec(text)) {
    const body = match[1];
    const start = match.index + 1;
    const declarations: { property: string; value: string; index: number }[] = [];
    const declaration = /(^|[;\s])([a-z-]+)\s*:\s*([^;]+)/g;
    for (let d = declaration.exec(body); d; d = declaration.exec(body)) {
      declarations.push({ property: d[2], value: d[3].trim(), index: start + d.index + d[1].length });
    }
    const left = declarations.find((d) => d.property === 'left')?.value;
    const right = declarations.find((d) => d.property === 'right')?.value;
    const symmetric = left !== undefined && left === right;
    for (const { property, value, index } of declarations) {
      const sidedProperty = SIDED_DECLARATION.test(property) && !(symmetric && (property === 'left' || property === 'right'));
      const sidedValue = /^(?:text-align|float|clear)$/.test(property) && /^(?:left|right)\b/.test(value);
      if (sidedProperty || sidedValue || sidedShorthand(property, value)) findings.push({ file, line: lineOf(index), kind: 'css', text: `${property}: ${value}` });
    }
    const apply = /@apply\s+([^;]+)/g;
    for (let a = apply.exec(body); a; a = apply.exec(body)) {
      for (const token of sidedClasses(a[1])) findings.push({ file, line: lineOf(start + a.index), kind: 'class', text: token });
    }
  }
  return findings;
}

// --- The web app --------------------------------------------------------------------------------

/** What the guard reads: the i18n guard's files, and the `.css` ones. */
export function directionGuardedFiles(webDir: string): string[] {
  return guardedFiles(webDir, /\.(ts|tsx|css)$/);
}

/**
 * An entry of `allowlist.json`: what is physical on purpose in a file, and why. With `text`, only
 * the findings of that text (`left`, a style placing a box from `getBoundingClientRect`); without,
 * the whole file (a map, a canvas drawn in pixels).
 */
export interface DirectionAllowlistEntry {
  file: string;
  text?: string;
  reason: string;
}

export function isDirectionAllowed(finding: DirectionFinding, allowlist: readonly DirectionAllowlistEntry[]): boolean {
  return allowlist.some((entry) => entry.file === finding.file && (entry.text === undefined || entry.text === finding.text));
}

/** The findings of one file of the web app, by its extension. */
function auditFile(file: string, source: string): DirectionFinding[] {
  return file.endsWith('.css') ? auditCss(file, source) : auditCode(file, source);
}

/** Every finding of `src/` (the test applies the allowlist, and checks each entry is still used). */
export function auditDirection(webDir: string): DirectionFinding[] {
  return directionGuardedFiles(webDir).flatMap((file) => auditFile(file, fs.readFileSync(path.join(webDir, file), 'utf8')));
}

/** The count of findings per file, files without any left out: the shape of `baseline.json`. */
export function countByFile(findings: readonly DirectionFinding[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const finding of findings) counts[finding.file] = (counts[finding.file] ?? 0) + 1;
  // A code-point order, the same on every machine.
  return Object.fromEntries(Object.entries(counts).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)));
}
