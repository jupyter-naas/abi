'use client';

/**
 * A feature's or a core service's access level (None, Read, Write, Admin, those it has), and the
 * actions each level brings, unfolded on demand. Styles: `workspace-features-*` (General's CSS).
 * With `emits` (Access › Core Services, #1869), each action is a line of its own followed by
 * what it emits.
 */
import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import { useText } from '@/i18n/message';
import { levelHint, type AccessLevel, type LevelRow } from '@/lib/access-model/access-levels';
import { useAccessLevelLabel } from './bulk-access';

export function AccessLevelChoice({
  row,
  value,
  mode,
  disabled = false,
  hideNone = false,
  allowed,
  emits,
  emitsNote,
  onChange,
}: {
  row: LevelRow;
  value: AccessLevel;
  mode: 'cap' | 'grant';
  disabled?: boolean;
  /** Without None (a feature's Nobody already says it), unless it is the level now. */
  hideNone?: boolean;
  /** The levels that may be picked (all when unset): the others are shown, disabled. */
  allowed?: AccessLevel[];
  /** What an action emits, after it on its own line. */
  emits?: (action: string) => ReactNode;
  /** Said once above the actions when `emits` is given: what the counts are. */
  emitsNote?: ReactNode;
  onChange: (level: AccessLevel) => void;
}) {
  const t = useTranslations('settings.workspace.shared.accessLevelChoice');
  const tc = useTranslations('common');
  const levelLabel = useAccessLevelLabel();
  const text = useText();
  const choices = row.choices.filter((level) => !(hideNone && level === 'none' && value !== 'none'));
  const brought = (['read', 'write', 'admin'] as const).filter((level) => row.actions[level]?.length);
  return (
    <div data-access-level={row.key}>
      <div className="workspace-features-choices" role="radiogroup" aria-label={t('accessTo', { label: row.label })}>
        {choices.map((level) => (
          <button
            key={level}
            type="button"
            role="radio"
            aria-checked={value === level}
            data-level={level}
            title={text(levelHint(level, mode))}
            disabled={disabled || (allowed !== undefined && !allowed.includes(level))}
            className="workspace-features-choice"
            onClick={() => value !== level && onChange(level)}
          >
            {levelLabel(level)}
          </button>
        ))}
      </div>
      {brought.length > 0 && (
        <details className="workspace-features-note" data-level-actions="">
          <summary>{tc('actions')}</summary>
          {emits && emitsNote ? <p data-emits-note="">{emitsNote}</p> : null}
          <ul>
            {brought.map((level) =>
              emits ? (
                <li key={level}>
                  <strong>{t('levelHeading', { level: levelLabel(level) })}</strong>
                  <ul data-level-action-list={level}>
                    {(row.actions[level] ?? []).map((action) => (
                      <li key={action} data-action-row={action} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <Ltr className="font-mono">{action}</Ltr>
                        {emits(action)}
                      </li>
                    ))}
                  </ul>
                </li>
              ) : (
                <li key={level}>
                  <strong>{t('levelHeading', { level: levelLabel(level) })}</strong> {(row.actions[level] ?? []).join(', ')}
                </li>
              ),
            )}
          </ul>
        </details>
      )}
    </div>
  );
}
