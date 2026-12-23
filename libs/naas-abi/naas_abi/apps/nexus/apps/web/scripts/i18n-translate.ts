/**
 * Catching up the languages that may lag (`src/i18n/README.md`). For whoever translates, never for a
 * pull request that adds or changes a label. Node 22.18 or later.
 *
 *   pnpm i18n:todo                      how many texts each language has to write
 *   pnpm i18n:todo de > todo.tsv        those of one: key, English, French, the present text
 *   pnpm i18n:apply de < done.tsv       writes `key<TAB>text` lines; refuses a text that does not fit
 *   pnpm i18n:done                      once every language is done: this English is what they follow
 *
 * To write: a key without a text, a text its message outgrew, and one whose English was reworded
 * since the last pass (`src/i18n/translated-from.json`, the `en.json` of that pass).
 */
import fs from 'node:fs';
import path from 'node:path';
import { compareMessages, tidyText } from '../src/i18n/compare.ts';
import { translationGaps } from '../src/i18n/translation-checks.ts';

type Tree = { [key: string]: string | Tree };

const root = path.resolve(import.meta.dirname, '..');
const catalog = (code: string) => path.join(root, 'messages', `${code}.json`);
const REFERENCE = path.join(root, 'src/i18n/translated-from.json');

const read = (file: string) => JSON.parse(fs.readFileSync(file, 'utf8')) as Tree;
const write = (file: string, tree: Tree) => fs.writeFileSync(file, `${JSON.stringify(tree, null, 2)}\n`);

function flatten(tree: Tree, prefix = '', out = new Map<string, string>()): Map<string, string> {
  for (const [name, value] of Object.entries(tree)) {
    if (typeof value === 'string') out.set(prefix + name, value);
    else flatten(value, `${prefix}${name}.`, out);
  }
  return out;
}

/** The texts in the shape and order of the English, without the keys that have none. */
function shape(source: Tree, texts: ReadonlyMap<string, string>, prefix = ''): Tree {
  const out: Tree = {};
  for (const [name, value] of Object.entries(source)) {
    if (typeof value === 'string') {
      const text = texts.get(prefix + name);
      if (text !== undefined) out[name] = text;
    } else out[name] = shape(value, texts, `${prefix}${name}.`);
  }
  return out;
}

const english = read(catalog('en'));
const source = flatten(english);
const reference = flatten(read(REFERENCE));

/** What keeps a text from being the translation of its message in `code`. */
const problemsOf = (message: string, text: string, code: string) => [...compareMessages(message, text, code), ...translationGaps(text, code)];

function todo(code: string): string[] {
  const texts = flatten(read(catalog(code)));
  return [...source.keys()].filter((key) => {
    const message = source.get(key) ?? '';
    const text = texts.get(key);
    if (message === '') return false;
    return text === undefined || reference.get(key) !== message || problemsOf(message, text, code).length > 0;
  });
}

const escape = (text: string) => text.replaceAll('\\', '\\\\').replaceAll('\n', '\\n').replaceAll('\t', '\\t');
const unescape = (text: string) => text.replace(/\\(.)/g, (_, c: string) => ({ n: '\n', t: '\t' })[c] ?? c);

const [command, code] = process.argv.slice(2);
const languages = (JSON.parse(fs.readFileSync(path.join(root, '../../languages.json'), 'utf8')) as { code: string }[])
  .map((language) => language.code)
  .filter((name) => name !== 'en' && name !== 'fr');
if (code && !languages.includes(code)) throw new Error(`${code} is not one of ${languages.join(', ')}`);

if (command === 'todo' && !code) {
  for (const name of languages) console.log(`${name}\t${todo(name).length}`);
} else if (command === 'todo') {
  const [french, texts] = [flatten(read(catalog('fr'))), flatten(read(catalog(code)))];
  for (const key of todo(code)) {
    console.log([key, source.get(key), french.get(key), texts.get(key)].map((text) => escape(text ?? '')).join('\t'));
  }
} else if (command === 'apply' && code) {
  const texts = flatten(read(catalog(code)));
  let refused = 0;
  for (const line of fs.readFileSync(0, 'utf8').split('\n').filter((l) => l.trim())) {
    const [key, written = ''] = line.split('\t');
    const message = source.get(key);
    const text = /^\s|\s$/.test(message ?? '') ? unescape(written) : tidyText(unescape(written), code);
    const problems = message === undefined || !text ? ['no such key, or no text'] : problemsOf(message, text, code);
    if (problems.length === 0) texts.set(key, text);
    else {
      refused += 1;
      console.error(`${key}: ${problems.map((p) => (typeof p === 'string' ? p : JSON.stringify(p))).join(', ')}`);
    }
  }
  // What no longer fits goes: the English shows in its place either way.
  for (const [key, text] of texts) {
    const message = source.get(key);
    if (message === undefined || compareMessages(message, text, code).length > 0) texts.delete(key);
  }
  write(catalog(code), shape(english, texts));
  if (refused > 0) process.exitCode = 1;
} else if (command === 'done') {
  write(REFERENCE, english);
} else {
  console.error('i18n-translate.ts todo [language] | apply <language> | done');
  process.exitCode = 1;
}
