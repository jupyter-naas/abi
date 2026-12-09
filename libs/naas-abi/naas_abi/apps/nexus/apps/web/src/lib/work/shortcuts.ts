/**
 * The keys of a Work page: one small registry for each page. A shortcut is a key (or a few
 * keys that do the same), a label and a handler. The "?" dialog lists the page's keys from
 * the registry, so what it says is what the page does.
 *
 * A key never acts:
 * - while the focus is in a field (an input, a textarea, a select, a contenteditable), unless
 *   the shortcut says `inFields` (only a ⌘/Ctrl combination may: ⌘S in the workflow editor);
 * - while a dialog or a menu is open (it has the keyboard);
 * - for ⌘P / Ctrl+P (Quick open), which no page may take: `register` refuses it;
 * - for any other ⌘/Ctrl, Alt or browser combination that no shortcut names: the browser keeps it;
 * - when the shortcut's `when` says no for the event (the focus is not where the key acts).
 *
 * A layer on top of a page (the board's side panel) registers its keys with `over`: while it
 * is mounted, each of its keys acts in place of the page's same key, and the "?" dialog lists
 * only the one that acts. Two layers may not take the same key.
 *
 * Key names are `KeyboardEvent.key` values (`j`, `ArrowDown`, `Enter`, `Escape`, `?`, `/`,
 * `[`), with `Shift+`, `Alt+` and `Mod+` (⌘ on a Mac, Ctrl elsewhere) in front. A letter is
 * written lower case: `Shift+n` is the capital. A symbol (`?`, `/`, `[`) matches whatever
 * Shift it took to type it.
 */

export interface Shortcut {
  /** The keys that run it: `['j', 'ArrowDown']`. */
  keys: string[];
  /** What it does, for the "?" dialog: "Next task". */
  label: string;
  run: (event: KeyboardEvent) => void;
  /** Also while the focus is in a field (⌘/Ctrl combinations only). */
  inFields?: boolean;
  /** A group heading in the "?" dialog. */
  group?: string;
  /**
   * Whether the key acts for this event (the editor's Enter: only on its canvas, not on a
   * focused button). When it says no, the key is not taken: the browser keeps it.
   */
  when?: (event: KeyboardEvent) => boolean;
}

export interface KeySpec {
  key: string;
  shift: boolean;
  alt: boolean;
  mod: boolean;
}

/** Quick open's key: never a page's. */
export const RESERVED_KEYS: readonly string[] = ['Mod+p'];

const MODIFIERS = new Set(['Shift', 'Alt', 'Mod']);

function isLetter(key: string): boolean {
  return /^[a-z]$/i.test(key);
}

/** A key name, read: `Shift+Enter` → `{key: 'Enter', shift: true, ...}`. */
export function parseKey(spec: string): KeySpec {
  // "+" itself is a key: "Shift++" or "+".
  const parts = spec === '+' ? ['+'] : spec.endsWith('++') ? [...spec.slice(0, -2).split('+'), '+'] : spec.split('+');
  const key = parts[parts.length - 1];
  const mods = new Set(parts.slice(0, -1));
  for (const mod of mods) {
    if (!MODIFIERS.has(mod)) throw new Error(`Unknown modifier ${mod} in ${spec}`);
  }
  if (!key) throw new Error(`No key in ${spec}`);
  return {
    key: isLetter(key) ? key.toLowerCase() : key,
    shift: mods.has('Shift'),
    alt: mods.has('Alt'),
    mod: mods.has('Mod'),
  };
}

function sameSpec(a: KeySpec, b: KeySpec): boolean {
  return a.key === b.key && a.shift === b.shift && a.alt === b.alt && a.mod === b.mod;
}

type KeyEventLike = Pick<KeyboardEvent, 'key' | 'shiftKey' | 'altKey' | 'metaKey' | 'ctrlKey'>;

/** Whether the event is the key `spec` names. */
export function keyMatches(spec: KeySpec, event: KeyEventLike): boolean {
  const mod = event.metaKey || event.ctrlKey;
  if (mod !== spec.mod || event.altKey !== spec.alt) return false;
  const key = isLetter(event.key) ? event.key.toLowerCase() : event.key;
  if (key !== spec.key) return false;
  // A symbol takes whatever Shift typing it needs ("?" is Shift+/ on most layouts).
  if (event.key.length === 1 && !isLetter(event.key) && !/^[0-9]$/.test(event.key)) return true;
  return event.shiftKey === spec.shift;
}

/** Whether the event is ⌘P / Ctrl+P. */
export function isReservedKey(event: KeyEventLike): boolean {
  return RESERVED_KEYS.some((spec) => keyMatches(parseKey(spec), event));
}

/** Whether the element takes typing: an input, a textarea, a select or a contenteditable. */
export function isTypingTarget(target: EventTarget | null | undefined): boolean {
  const element = target as HTMLElement | null | undefined;
  if (!element || typeof element !== 'object' || !('tagName' in element)) return false;
  const tag = String(element.tagName).toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (element.isContentEditable) return true;
  // jsdom and some editors: the attribute without the computed property.
  const editable = element.getAttribute?.('contenteditable');
  return editable === '' || editable === 'true' || editable === 'plaintext-only';
}

/** What has the keyboard instead of the page: an open dialog (the kit's, or any modal), or a menu. */
export const OVERLAY_SELECTOR = '[role="dialog"], [role="alertdialog"], [role="menu"], [role="listbox"]';

/** Whether a dialog or a menu is open in `root`. */
export function overlayOpen(root: Pick<Document, 'querySelector'> | null | undefined): boolean {
  return Boolean(root?.querySelector(OVERLAY_SELECTOR));
}

export interface RegisterOptions {
  /** A layer on top of the page: its keys act in place of the page's same keys while registered. */
  over?: boolean;
}

export interface ShortcutRegistry {
  /**
   * Add shortcuts; returns their removal. Throws for a reserved key or a key taken twice (at the
   * same level: a page's key and a layer's key `over` it may be the same).
   */
  register(shortcuts: Shortcut[], options?: RegisterOptions): () => void;
  /**
   * Run the shortcut of `event`, if any may run now. Returns whether one ran (then the
   * event's default is prevented).
   */
  handle(event: KeyboardEvent, root?: Pick<Document, 'querySelector'> | null): boolean;
  /** The shortcuts that act now, in their order: what the "?" dialog lists (one a layer hides is left out). */
  list(): Shortcut[];
  /** Called after each register and removal. Returns the unsubscribe. */
  subscribe(listener: () => void): () => void;
}

export function createShortcutRegistry(): ShortcutRegistry {
  const entries: { shortcut: Shortcut; specs: KeySpec[]; over: boolean }[] = [];
  const listeners = new Set<() => void>();
  const changed = () => listeners.forEach((listener) => listener());
  const layered = (spec: KeySpec) => entries.some((entry) => entry.over && entry.specs.some((other) => sameSpec(other, spec)));

  return {
    register(shortcuts, options = {}) {
      const over = options.over ?? false;
      const added = shortcuts.map((shortcut) => {
        const specs = shortcut.keys.map(parseKey);
        for (const spec of specs) {
          if (RESERVED_KEYS.some((reserved) => sameSpec(parseKey(reserved), spec))) {
            throw new Error(`${shortcut.label}: ⌘P / Ctrl+P is Quick open's`);
          }
          if (shortcut.inFields && !spec.mod) {
            throw new Error(`${shortcut.label}: only a ⌘/Ctrl combination may act in a field`);
          }
          const taken = entries.find((entry) => entry.over === over && entry.specs.some((other) => sameSpec(other, spec)));
          if (taken) throw new Error(`${shortcut.label}: its key is ${taken.shortcut.label}'s`);
        }
        return { shortcut, specs, over };
      });
      entries.push(...added);
      changed();
      return () => {
        for (const entry of added) {
          const at = entries.indexOf(entry);
          if (at >= 0) entries.splice(at, 1);
        }
        changed();
      };
    },
    handle(event, root = typeof document === 'undefined' ? null : document) {
      if (event.defaultPrevented || event.isComposing) return false;
      if (isReservedKey(event)) return false;
      if (overlayOpen(root)) return false;
      const matching = entries.filter((entry) => entry.specs.some((spec) => keyMatches(spec, event)));
      // A layer's key acts in place of the page's.
      const found = matching.find((entry) => entry.over) ?? matching[0];
      if (!found) return false;
      if (isTypingTarget(event.target) && !found.shortcut.inFields) return false;
      if (found.shortcut.when && !found.shortcut.when(event)) return false;
      event.preventDefault();
      found.shortcut.run(event);
      return true;
    },
    list() {
      return entries
        .filter((entry) => entry.over || !entry.specs.every(layered))
        .map((entry) => entry.shortcut);
    },
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

const KEY_LABELS: Record<string, string> = {
  ArrowUp: '↑',
  ArrowDown: '↓',
  ArrowLeft: '←',
  ArrowRight: '→',
  Enter: '↵',
  Escape: 'Esc',
  Delete: 'Delete',
  Backspace: '⌫',
  ' ': 'Space',
};

/** A key as the "?" dialog shows it: its parts, `['⌘', 'S']` or `['Ctrl', 'S']`. */
export function keyLabel(spec: string, mac: boolean): string[] {
  const parsed = parseKey(spec);
  const parts: string[] = [];
  if (parsed.mod) parts.push(mac ? '⌘' : 'Ctrl');
  if (parsed.alt) parts.push(mac ? '⌥' : 'Alt');
  if (parsed.shift) parts.push(mac ? '⇧' : 'Shift');
  const key = KEY_LABELS[parsed.key] ?? (parsed.key.length === 1 ? parsed.key.toUpperCase() : parsed.key);
  parts.push(parsed.mod || parsed.alt || parsed.shift ? key : (KEY_LABELS[parsed.key] ?? parsed.key));
  return parts;
}

/** Whether the browser runs on a Mac (⌘ rather than Ctrl). */
export function isMacPlatform(nav: { platform?: string; userAgent?: string } | undefined = typeof navigator === 'undefined' ? undefined : navigator): boolean {
  const text = `${nav?.platform ?? ''} ${nav?.userAgent ?? ''}`;
  return /Mac|iPhone|iPad|iPod/i.test(text);
}
