'use client';

/**
 * The keys of the Work pages: one registry (`lib/work/shortcuts.ts`) for the page open,
 * given by the Work layout. A page registers its keys with `useShortcuts`; "?" opens the
 * dialog that lists them (`ShortcutsDialog`).
 */
import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { Keyboard } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Dialog } from '@/components/ui/dialog';
import {
  createShortcutRegistry,
  isMacPlatform,
  keyLabel,
  type RegisterOptions,
  type Shortcut,
  type ShortcutRegistry,
} from '@/lib/work/shortcuts';
import './work.css';

const Context = createContext<ShortcutRegistry | null>(null);

export const HELP_KEY = '?';

/** The registry of the page open, and the "?" dialog. */
export function WorkShortcutsProvider({ children }: { children: ReactNode }) {
  const t = useTranslations('work.shortcuts');
  const registry = useMemo(() => createShortcutRegistry(), []);
  const [open, setOpen] = useState(false);

  useEffect(
    () => registry.register([{ keys: [HELP_KEY], label: t('title'), run: () => setOpen(true) }]),
    [registry, t],
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      registry.handle(event);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [registry]);

  return (
    <Context.Provider value={registry}>
      {children}
      <ShortcutsDialog open={open} onClose={() => setOpen(false)} registry={registry} />
    </Context.Provider>
  );
}

/**
 * Register a page's keys while it is mounted. The handlers may change on each render; the
 * keys and labels register again only when they change. `over`: a layer on top of the page
 * (the board's side panel), whose keys act in place of the page's same keys.
 */
export function useShortcuts(shortcuts: Shortcut[], options: RegisterOptions = {}): void {
  const registry = useContext(Context);
  const latest = useRef(shortcuts);
  latest.current = shortcuts;
  const over = options.over ?? false;
  const signature = shortcuts
    .map((s) => `${s.keys.join(' ')}|${s.label}|${s.group ?? ''}|${s.inFields ? 1 : 0}`)
    .join('\n');
  useEffect(() => {
    if (!registry) return;
    return registry.register(
      latest.current.map((shortcut, index) => ({
        ...shortcut,
        run: (event: KeyboardEvent) => latest.current[index]?.run(event),
      })),
      { over },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [registry, signature, over]);
}

function useRegistered(registry: ShortcutRegistry): Shortcut[] {
  const snapshot = useRef<Shortcut[]>(registry.list());
  return useSyncExternalStore(
    (notify) =>
      registry.subscribe(() => {
        snapshot.current = registry.list();
        notify();
      }),
    () => snapshot.current,
    () => snapshot.current,
  );
}

/** The groups of `shortcuts` in their order, "?" last. */
export function shortcutGroups(shortcuts: Shortcut[]): { label: string; items: Shortcut[] }[] {
  const help = shortcuts.filter((s) => s.keys.includes(HELP_KEY));
  const rest = shortcuts.filter((s) => !s.keys.includes(HELP_KEY));
  const groups: { label: string; items: Shortcut[] }[] = [];
  for (const shortcut of [...rest, ...help]) {
    const label = shortcut.keys.includes(HELP_KEY) ? '' : (shortcut.group ?? '');
    const group = groups.find((g) => g.label === label) ?? groups[groups.push({ label, items: [] }) - 1];
    group.items.push(shortcut);
  }
  // The ungrouped ones (and "?") last.
  return [...groups.filter((g) => g.label), ...groups.filter((g) => !g.label)];
}

/** The keys of the page open, from its registry. */
export function ShortcutsDialog({
  open,
  onClose,
  registry,
}: {
  open: boolean;
  onClose: () => void;
  registry: ShortcutRegistry;
}) {
  const t = useTranslations('work.shortcuts');
  const shortcuts = useRegistered(registry);
  const mac = useMemo(() => isMacPlatform(), []);
  if (!open) return null;
  return (
    <Dialog
      title={t('title')}
      description={t('description')}
      icon={<Keyboard size={18} aria-hidden="true" />}
      onClose={onClose}
      size="md"
      data-testid="work-shortcuts-dialog"
    >
      {shortcutGroups(shortcuts).map((group) => (
        <section key={group.label || 'other'} className="work-shortcuts-group" aria-label={group.label || t('other')}>
          {group.label && <p className="work-shortcuts-group-label">{group.label}</p>}
          <ul className="work-shortcuts-list">
            {group.items.map((shortcut) => (
              <li key={shortcut.label} className="work-shortcuts-row">
                <span>{shortcut.label}</span>
                <span className="work-shortcuts-keys">
                  {shortcut.keys.map((key, index) => (
                    <span key={key} className="work-shortcuts-key">
                      {index > 0 && <span aria-hidden="true">/</span>}
                      {keyLabel(key, mac).map((part) => (
                        <kbd key={part} className="work-shortcuts-kbd">
                          {part}
                        </kbd>
                      ))}
                    </span>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </Dialog>
  );
}
