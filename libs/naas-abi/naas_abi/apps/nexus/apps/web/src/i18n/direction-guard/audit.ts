import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';

/**
 * The right-to-left guard's audit (#2241, D7 and D8): what in `src/` is tied to a side of the screen
 * instead of to the start or the end of the line, and so does not mirror when the page reads right to
 * left. Counted:
 *
 * - `class`: a Tailwind class (`ml-2`, `pr-4`, `left-0`, `border-l`, `rounded-r-md`, `text-left`,
 *   `space-x-2`…), in any string of a `.ts` / `.tsx` file or in an `@apply`. A pair that is the same
 *   on both sides (`left-0 right-0`, `pl-4 pr-4`) is symmetric and not counted, nor is `left-1/2`
 *   (centring), nor a class under `ltr:` or `rtl:`, which says its side on purpose;
 * - `style`: a style property in code (`marginLeft`, `paddingRight`, `left`, `borderLeft…`,
 *   `textAlign: 'left'`), apart from a `left` and a `right` of the same value in one object, and from
 *   a box (`left`, `right`, `top` and `bottom` together: bounds, a rectangle);
 * - `css`: a declaration of a `.css` file (`margin-left`, `padding-right`, `left`, `border-left…`,
 *   `text-align: left`, `float: right`), with the same symmetric exception within a rule;
 * - `side`: a Radix `side="left" | "right"`, which Radix does not mirror (its `align="start"` is);
 * - `icon`: a lucide icon that points a way (ChevronRight, ArrowLeft, PanelLeft, LogOut, Send…)
 *   drawn without `rtl-mirror`, the class that turns it in a right-to-left page.
 *
 * Its logical counterpart is the fix: `ms-`/`me-`, `ps-`/`pe-`, `start-`/`end-`, `border-s`/`border-e`,
 * `rounded-s`/`rounded-e`, `text-start`/`text-end`, `gap-`, `marginInlineStart`, `inset-inline-start`.
 */

export type DirectionFindingKind = 'class' | 'style' | 'css' | 'side' | 'icon';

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
    ].join('|') +
    ')$',
);

/** A centring class: `left-1/2` with `-translate-x-1/2` is the same in both directions. */
const CENTRING = /^-?(left|right)-1\/2$/;

/** The class of the other side: `ml-2` ↔ `mr-2`, `left-0` ↔ `right-0`, `rounded-tl-md` ↔ `rounded-tr-md`. */
function otherSide(core: string): string {
  return core
    .replace(/\bleft\b|\bright\b/, (side) => (side === 'left' ? 'right' : 'left'))
    .replace(/^(-?(?:scroll-)?[mp])([lr])-/, (_, head: string, side: string) => `${head}${side === 'l' ? 'r' : 'l'}-`)
    .replace(/^(border-)([lr])\b/, (_, head: string, side: string) => `${head}${side === 'l' ? 'r' : 'l'}`)
    .replace(/^(rounded-[tb]?)([lr])\b/, (_, head: string, side: string) => `${head}${side === 'l' ? 'r' : 'l'}`);
}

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
    .filter(({ core, variant }) => /^(?:space|divide)-x|^text-|^(?:float|clear)-|^bg-gradient/.test(core) || !present.has(`${variant}|${otherSide(core)}`))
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

// --- Icons --------------------------------------------------------------------------------------

/** Lucide icons that point a way (back, next, open, a panel's side, out, send): they turn in a right-to-left page. */
export const DIRECTIONAL_ICONS = new Set([
  'ArrowLeft', 'ArrowRight', 'ArrowLeftToLine', 'ArrowRightToLine', 'ArrowLeftFromLine', 'ArrowRightFromLine',
  'ArrowBigLeft', 'ArrowBigRight', 'ChevronLeft', 'ChevronRight', 'ChevronsLeft', 'ChevronsRight',
  'ChevronFirst', 'ChevronLast', 'CircleArrowLeft', 'CircleArrowRight', 'CircleChevronLeft', 'CircleChevronRight',
  'MoveLeft', 'MoveRight', 'StepBack', 'StepForward', 'PanelLeft', 'PanelRight', 'PanelLeftClose', 'PanelLeftOpen',
  'PanelRightClose', 'PanelRightOpen', 'LogIn', 'LogOut', 'Reply', 'ReplyAll', 'Forward', 'Send', 'SendHorizontal',
  'IndentIncrease', 'IndentDecrease', 'ListIndentIncrease', 'ListIndentDecrease', 'TextQuote',
]);

/** The lucide name an import stands for (`ChevronRightIcon`, `LucideChevronRight` → `ChevronRight`). */
function lucideName(name: string): string {
  return name.replace(/^Lucide/, '').replace(/Icon$/, '');
}

export const MIRROR_CLASS = 'rtl-mirror';

// --- Code files ---------------------------------------------------------------------------------

function stringsOf(node: ts.Node): string[] {
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return [node.text];
  if (ts.isTemplateExpression(node)) return [node.head.text, ...node.templateSpans.map((span) => span.literal.text)];
  return [];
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

  // The local names of the directional icons imported from lucide-react.
  const icons = new Set<string>();
  for (const statement of sf.statements) {
    if (!ts.isImportDeclaration(statement) || !ts.isStringLiteral(statement.moduleSpecifier)) continue;
    if (!statement.moduleSpecifier.text.startsWith('lucide-react')) continue;
    const bindings = statement.importClause?.namedBindings;
    if (!bindings || !ts.isNamedImports(bindings)) continue;
    for (const element of bindings.elements) {
      const imported = (element.propertyName ?? element.name).text;
      if (DIRECTIONAL_ICONS.has(lucideName(imported))) icons.add(element.name.text);
    }
  }

  const visit = (node: ts.Node): void => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;

    for (const value of stringsOf(node)) {
      for (const token of sidedClasses(value)) add(node, 'class', token);
    }

    if (ts.isObjectLiteralExpression(node)) {
      const sides = new Map<string, string>();
      for (const property of node.properties) {
        if (ts.isPropertyAssignment(property) && (propertyName(property.name, sf) === 'left' || propertyName(property.name, sf) === 'right')) {
          sides.set(propertyName(property.name, sf)!, property.initializer.getText(sf));
        }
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
          const value = stringsOf(property.initializer)[0];
          if (value === 'left' || value === 'right') add(property, 'style', `${name}: ${value}`);
        }
      }
    }

    if (ts.isJsxAttribute(node) && node.name.getText(sf) === 'side' && node.initializer) {
      const value = ts.isStringLiteral(node.initializer)
        ? node.initializer.text
        : ts.isJsxExpression(node.initializer) && node.initializer.expression
          ? stringsOf(node.initializer.expression)[0]
          : undefined;
      if (value === 'left' || value === 'right') add(node, 'side', `side="${value}"`);
    }

    if ((ts.isJsxSelfClosingElement(node) || ts.isJsxOpeningElement(node)) && icons.has(node.tagName.getText(sf))) {
      const className = node.attributes.properties.find(
        (attribute): attribute is ts.JsxAttribute => ts.isJsxAttribute(attribute) && attribute.name.getText(sf) === 'className',
      );
      if (!className?.initializer?.getText(sf).includes(MIRROR_CLASS)) add(node, 'icon', node.tagName.getText(sf));
    }

    ts.forEachChild(node, visit);
  };
  visit(sf);
  return findings;
}

// --- CSS files ----------------------------------------------------------------------------------

const SIDED_DECLARATION =
  /^(?:margin|padding|scroll-margin|scroll-padding)-(?:left|right)$|^(?:left|right)$|^border-(?:left|right)(?:-(?:width|color|style))?$|^border-(?:top|bottom)-(?:left|right)-radius$/;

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
      if (SIDED_DECLARATION.test(property) && !(symmetric && (property === 'left' || property === 'right'))) {
        findings.push({ file, line: lineOf(index), kind: 'css', text: `${property}: ${value}` });
      } else if (/^(?:text-align|float|clear)$/.test(property) && /^(?:left|right)\b/.test(value)) {
        findings.push({ file, line: lineOf(index), kind: 'css', text: `${property}: ${value}` });
      }
    }
    const apply = /@apply\s+([^;]+)/g;
    for (let a = apply.exec(body); a; a = apply.exec(body)) {
      for (const token of sidedClasses(a[1])) findings.push({ file, line: lineOf(start + a.index), kind: 'class', text: token });
    }
  }
  return findings;
}

// --- The web app --------------------------------------------------------------------------------

/** What the guard reads: every `.ts`, `.tsx` and `.css` under `src/`, tests and declarations apart. */
export function directionGuardedFiles(webDir: string): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      const rel = path.relative(webDir, full).split(path.sep).join('/');
      if (entry.isDirectory()) {
        if (entry.name === 'node_modules' || entry.name === '__tests__' || rel === 'src/lib/testing') continue;
        walk(full);
      } else if (
        /\.(ts|tsx|css)$/.test(entry.name) &&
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
export function auditFile(file: string, source: string): DirectionFinding[] {
  return file.endsWith('.css') ? auditCss(file, source) : auditCode(file, source);
}

/** Every finding of `src/`, the allowlist applied. */
export function auditDirection(webDir: string, allowlist: readonly DirectionAllowlistEntry[] = []): DirectionFinding[] {
  return directionGuardedFiles(webDir)
    .flatMap((file) => auditFile(file, fs.readFileSync(path.join(webDir, file), 'utf8')))
    .filter((finding) => !isDirectionAllowed(finding, allowlist));
}

/** The count of findings per file, files without any left out: the shape of `baseline.json`. */
export function countByFile(findings: readonly DirectionFinding[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const finding of findings) counts[finding.file] = (counts[finding.file] ?? 0) + 1;
  return Object.fromEntries(Object.entries(counts).sort(([a], [b]) => a.localeCompare(b)));
}
