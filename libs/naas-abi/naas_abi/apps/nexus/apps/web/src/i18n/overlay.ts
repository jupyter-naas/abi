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
 * `catalog` with the messages of `english` where it has none: only English and French hold every
 * key, another language shows the English until it is translated. A key English lost is left out.
 */
export function completeMessages<T extends MessageTree>(english: T, catalog: MessageTree): T {
  const out: MessageTree = {};
  for (const [name, source] of Object.entries(english)) {
    const own = catalog[name];
    if (typeof source === 'string') out[name] = typeof own === 'string' ? own : source;
    else out[name] = typeof own === 'object' ? completeMessages(source, own) : source;
  }
  return out as T;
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
