/**
 * What Nexus keeps in the browser's storage, and its removal at sign-out.
 *
 * The web origin is Nexus's alone, and its keys come in many shapes (`nexus-…` stores,
 * `nexus:…` and `nexus.…` selections and panes, `graph-imports-<ws>`, column widths…),
 * so a sign-out, and a session the API no longer knows, remove every key of
 * `localStorage` and `sessionStorage` but the device's own preferences
 * (`DEVICE_PREFERENCE_KEYS`): the next person on the browser reads nothing of the last
 * one, and a key added later is covered without a list to update (#904, Gn5).
 */

/** Kept across a sign-out: the device's light/dark choice (next-themes), not anyone's data. */
export const DEVICE_PREFERENCE_KEYS: readonly string[] = ['theme'];

/** The persisted stores' keys: removed by name too, should a storage not list its keys. */
export const NEXUS_STORE_KEYS = [
  'nexus-workspace-storage',
  'nexus-integrations',
  'nexus-agents',
  'nexus-skills',
  'nexus-search',
  'nexus-ontology',
  'nexus-knowledge-graph',
  'nexus-servers',
  'nexus-models',
  'nexus-maps',
  'nexus-datasets',
  'nexus-search-scopes',
] as const;

function keysOf(storage: Storage): string[] {
  const keys: string[] = [...NEXUS_STORE_KEYS];
  try {
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (key !== null && !keys.includes(key)) keys.push(key);
    }
  } catch {
    // A storage that cannot list its keys: the stores' keys, by name, are all we remove.
  }
  return keys.filter((key) => !DEVICE_PREFERENCE_KEYS.includes(key));
}

/** Every key of `storages` but the device's preferences, removed; returns them. */
export function clearNexusStorage(storages: (Storage | undefined)[]): string[] {
  const removed = new Set<string>();
  for (const storage of storages) {
    if (!storage) continue;
    try {
      for (const key of keysOf(storage)) {
        if (typeof storage.getItem === 'function' && storage.getItem(key) === null) continue;
        storage.removeItem(key);
        removed.add(key);
      }
    } catch {
      // Storage refused (private mode, SSR): nothing kept there to clear.
    }
  }
  return [...removed];
}

/** The browser's storages: during a view, its own `localStorage` kept aside (view-storage-guard). */
export function browserStorages(): (Storage | undefined)[] {
  if (typeof window === 'undefined') return [];
  const read = (name: 'localStorage' | 'sessionStorage') => {
    try {
      return window[name];
    } catch {
      return undefined;
    }
  };
  const real = (window as { __nexusRealLocalStorage?: Storage }).__nexusRealLocalStorage;
  return [real, read('localStorage'), read('sessionStorage')];
}
