/**
 * `pnpm i18n:prune`: takes out of the catalogs that may lag (every language but English and French)
 * the texts that no longer fit `en.json`: a key it dropped, a message whose variables, tags or forms
 * changed. The English shows in their place until someone translates it again (`src/i18n/README.md`).
 */
import fs from 'node:fs';
import path from 'node:path';
import { compareMessages } from '../src/i18n/compare.ts';

type Tree = { [key: string]: string | Tree };

const dir = path.resolve(import.meta.dirname, '../messages');
const read = (code: string) => JSON.parse(fs.readFileSync(path.join(dir, `${code}.json`), 'utf8')) as Tree;

/** `own` without what does not fit `english`, in its order. */
function prune(own: Tree, english: Tree, code: string, removed: string[], prefix = ''): Tree {
  const out: Tree = {};
  for (const [name, source] of Object.entries(english)) {
    const mine = own[name];
    if (typeof source !== 'string') {
      const child = typeof mine === 'object' ? prune(mine, source, code, removed, `${prefix}${name}.`) : {};
      if (Object.keys(child).length > 0 || Object.keys(source).length === 0) out[name] = child;
    } else if (typeof mine === 'string') {
      if (compareMessages(source, mine, code).length === 0) out[name] = mine;
      else removed.push(prefix + name);
    }
  }
  for (const name of Object.keys(own)) if (!(name in english)) removed.push(prefix + name);
  return out;
}

const english = read('en');
const codes = fs.readdirSync(dir).map((file) => path.basename(file, '.json'));
for (const code of codes.filter((name) => name !== 'en' && name !== 'fr')) {
  const removed: string[] = [];
  const pruned = prune(read(code), english, code, removed);
  if (removed.length === 0) continue;
  fs.writeFileSync(path.join(dir, `${code}.json`), `${JSON.stringify(pruned, null, 2)}\n`);
  console.log(`${code}: ${removed.length} removed (${removed.slice(0, 5).join(', ')}${removed.length > 5 ? '…' : ''})`);
}
