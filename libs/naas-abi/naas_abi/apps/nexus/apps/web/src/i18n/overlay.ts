import { compareMessages } from './compare';

/**
 * The texts an administrator changed (Platform settings › Language), over a catalog (#2193). Pure.
 */
export type MessageTree = { [key: string]: string | MessageTree };

/** Every message of a catalog, by its dotted key. */
export function flattenMessages(tree: MessageTree): Map<string, string> {
  const out = new Map<string, string>();
  const walk = (node: MessageTree, path: string) => {
    for (const [name, value] of Object.entries(node)) {
      if (typeof value === 'string') out.set(path + name, value);
      else walk(value, `${path}${name}.`);
    }
  };
  walk(tree, '');
  return out;
}

/**
 * `catalog`, a language's file, completed with `english`: only English and French are kept whole by
 * every pull request. The English shows where the file has no text, and where its text no longer
 * keeps the variables, tags or forms of an English message that changed since. A key English lost is
 * left out. So whoever changes an English message has nothing to do in the other files.
 */
export function completeMessages<T extends MessageTree>(english: T, catalog: MessageTree, locale: string): T {
  const out: MessageTree = {};
  for (const [name, source] of Object.entries(english)) {
    const own = catalog[name];
    if (typeof source !== 'string') {
      out[name] = typeof own === 'object' ? completeMessages(source, own, locale) : source;
    } else {
      out[name] = typeof own === 'string' && compareMessages(source, own, locale).length === 0 ? own : source;
    }
  }
  return out as T;
}

/** The texts of a language's file that Nexus shows (`completeMessages`), by key. */
export function fittingTexts(
  english: ReadonlyMap<string, string>,
  own: ReadonlyMap<string, string>,
  locale: string,
): Map<string, string> {
  return new Map(
    [...own].filter(([key, text]) => {
      const source = english.get(key);
      return source !== undefined && compareMessages(source, text, locale).length === 0;
    }),
  );
}

function messageAt(tree: MessageTree, path: readonly string[]): string | null {
  let node: string | MessageTree | undefined = tree;
  for (const name of path) {
    if (typeof node !== 'object' || !Object.hasOwn(node, name)) return null;
    node = node[name];
  }
  return typeof node === 'string' ? node : null;
}

/**
 * `base` with `texts` (key → text) in place of its messages. `base` is not changed: only the
 * objects on the way to a text are copied. A text is left out, and the catalog's shows, when its
 * key is gone from `english` or when it no longer keeps the English message's variables, plural
 * forms and tags: an upgrade may have dropped or changed the message since it was saved.
 */
export function overlayTexts<T extends MessageTree>(
  base: T,
  english: MessageTree,
  texts: Readonly<Record<string, string>>,
  locale: string,
): T {
  const root: MessageTree = { ...base };
  const copied = new Set<MessageTree>([root]);
  for (const [key, text] of Object.entries(texts)) {
    const path = key.split('.');
    const source = messageAt(english, path);
    if (source === null || messageAt(base, path) === null) continue;
    if (compareMessages(source, text, locale).length > 0) continue;
    let node = root;
    for (const name of path.slice(0, -1)) {
      let child = node[name] as MessageTree;
      if (!copied.has(child)) {
        child = { ...child };
        copied.add(child);
        node[name] = child;
      }
      node = child;
    }
    node[path[path.length - 1]] = text;
  }
  return root as T;
}
