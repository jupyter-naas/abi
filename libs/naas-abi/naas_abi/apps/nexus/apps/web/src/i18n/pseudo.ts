import { parse, TYPE, type MessageFormatElement } from '@formatjs/icu-messageformat-parser';
import { printAST } from '@formatjs/icu-messageformat-parser/printer.js';
import type { MessageTree } from './overlay';

/**
 * The pseudo-language (D8, development only): every message of `en.json`, accented, about 40 %
 * longer and between brackets, so a text that is not translated (plain English), a raw key, or a
 * label clipped by its box (a missing bracket) shows at a glance. Variables, plurals, selects and
 * tags are kept as they are: only the words change.
 */

const ACCENTS: Record<string, string> = {
  a: 'á', b: 'ƀ', c: 'ç', d: 'ð', e: 'é', f: 'ƒ', g: 'ĝ', h: 'ĥ', i: 'í', j: 'ĵ', k: 'ķ', l: 'ļ', m: 'ɱ',
  n: 'ñ', o: 'ó', p: 'þ', q: 'ǫ', r: 'ŕ', s: 'š', t: 'ţ', u: 'ú', v: 'ṽ', w: 'ŵ', x: 'ẋ', y: 'ý', z: 'ž',
  A: 'Á', B: 'Ɓ', C: 'Ç', D: 'Ð', E: 'É', F: 'Ƒ', G: 'Ĝ', H: 'Ĥ', I: 'Í', J: 'Ĵ', K: 'Ķ', L: 'Ļ', M: 'Ṁ',
  N: 'Ñ', O: 'Ó', P: 'Þ', Q: 'Ǫ', R: 'Ŕ', S: 'Š', T: 'Ţ', U: 'Ú', V: 'Ṽ', W: 'Ŵ', X: 'Ẋ', Y: 'Ý', Z: 'Ž',
};

/** How much longer a pseudo message is than its English (French and German run 20 to 40 % longer). */
const PSEUDO_EXPANSION = 0.4;

function accent(text: string): string {
  return text.replace(/[A-Za-z]/g, (letter) => ACCENTS[letter] ?? letter);
}

/** The visible letters of a message's literal text (its length before expansion). */
function literalLength(elements: MessageFormatElement[]): number {
  let length = 0;
  for (const element of elements) {
    if (element.type === TYPE.literal) length += element.value.length;
    else if (element.type === TYPE.tag) length += literalLength(element.children);
    else if (element.type === TYPE.plural || element.type === TYPE.select) {
      const other = element.options.other?.value;
      if (other) length += literalLength(other);
    }
  }
  return length;
}

/** A message's literal texts through `change`; variables, plurals, selects and tags kept as they are. */
function mapLiterals(elements: MessageFormatElement[], change: (text: string) => string): MessageFormatElement[] {
  return elements.map((element) => {
    if (element.type === TYPE.literal) return { ...element, value: change(element.value) };
    if (element.type === TYPE.tag) return { ...element, children: mapLiterals(element.children, change) };
    if (element.type === TYPE.plural || element.type === TYPE.select) {
      const options = Object.fromEntries(
        Object.entries(element.options).map(([key, option]) => [key, { ...option, value: mapLiterals(option.value, change) }]),
      );
      return { ...element, options } as MessageFormatElement;
    }
    return element;
  });
}

/** One message in the pseudo-language: `Save` → `[Šáṽé ~]`. */
export function pseudoMessage(message: string): string {
  const ast = parse(message, { ignoreTag: false });
  const padding = Math.max(1, Math.round(literalLength(ast) * PSEUDO_EXPANSION) - 3);
  const literal = (value: string) => ({ type: TYPE.literal, value }) as MessageFormatElement;
  return printAST([literal('['), ...mapLiterals(ast, accent), literal(` ${'~'.repeat(padding)}]`)]);
}

/** Every string of a catalog through `transformMessage`, same keys. */
function mapMessages<T extends MessageTree>(messages: T, transformMessage: (message: string) => string): T {
  const out: MessageTree = {};
  for (const [key, value] of Object.entries(messages)) {
    out[key] = typeof value === 'string' ? transformMessage(value) : mapMessages(value, transformMessage);
  }
  return out as T;
}

/** The whole catalog in the pseudo-language, same keys. */
export function pseudoMessages<T extends MessageTree>(messages: T): T {
  return mapMessages(messages, pseudoMessage);
}

/** Right-to-left override … pop directional formatting: the letters between them run right to left. */
const RLO = '\u202E';
const PDF = '\u202C';

/** Words between an override, the spaces around left outside, where the words around a variable expect them. */
function overrideRtl(text: string): string {
  const [, before, words, after] = /^(\s*)([\s\S]*?)(\s*)$/.exec(text)!;
  return words ? `${before}${RLO}${words}${PDF}${after}` : text;
}

/**
 * One message in the mirrored pseudo-language (#2242): its words written right to left, as Android's
 * `ar-XB` does (`Save` → `evaS` on screen). Its letters then behave like Arabic ones: a figure, a
 * ratio or a path placed among them moves as it would in Arabic, a label that does not follow the
 * page's direction shows at once. Variables, plurals, selects and tags are kept as they are.
 */
export function mirroredMessage(message: string): string {
  return printAST(mapLiterals(parse(message, { ignoreTag: false }), overrideRtl));
}

/** The whole catalog in the mirrored pseudo-language, same keys. */
export function mirroredMessages<T extends MessageTree>(messages: T): T {
  return mapMessages(messages, mirroredMessage);
}
