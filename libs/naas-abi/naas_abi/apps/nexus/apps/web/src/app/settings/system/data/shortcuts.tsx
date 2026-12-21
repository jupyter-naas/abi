'use client';

/** The keyboard map, opened with ``?``. */
import { Keyboard } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Dialog } from '@/components/ui/dialog';
import { Kbd } from './data-ui';

export const SHORTCUTS = [
  { keys: ['/'], id: 'search' },
  { keys: ['↑', '↓'], id: 'move' },
  { keys: ['↵'], id: 'open' },
  { keys: ['⌫'], id: 'up' },
  { keys: ['Esc'], id: 'close' },
  { keys: ['N'], id: 'new' },
  { keys: ['E'], id: 'edit' },
  { keys: ['D'], id: 'download' },
  { keys: ['R'], id: 'refresh' },
  { keys: ['⌘', '⌫'], id: 'delete' },
  { keys: ['⌘', 'S'], id: 'save' },
  { keys: ['?'], id: 'list' },
] as const satisfies readonly { keys: readonly string[]; id: string }[];

export function ShortcutsSheet({ onClose }: { onClose: () => void }) {
  const t = useTranslations('settings.platform.system.data.shortcuts');
  return (
    <Dialog title={t('title')} icon={<Keyboard size={18} />} onClose={onClose}>
      <dl className="data-shortcuts">
        {SHORTCUTS.map((s) => (
          <div key={s.id} className="data-shortcut">
            <dt>{t(`items.${s.id}`)}</dt>
            <dd>
              {s.keys.map((k) => (
                <Kbd key={k}>{k}</Kbd>
              ))}
            </dd>
          </div>
        ))}
      </dl>
    </Dialog>
  );
}
