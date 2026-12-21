'use client';

/**
 * Batch changes of access on a settings table (Access › Features, Core Services): a checkbox per
 * row and one in the header (select all, or none), and a bar while rows are selected that sets
 * their access to one level, asked first in a modal. The page applies the level (`onApply`) in one
 * write and says which rows the level does not fit (`bulkSkipped`).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import type { AccessLevel } from '@/lib/access-model/access-levels';
import '@/app/organizations/[orgId]/settings/users/users.css';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import './bulk-access.css';

export type RowSelection = {
  selected: ReadonlySet<string>;
  toggle: (key: string) => void;
  /** Select every one of `keys`, or none of them when they all are. */
  toggleAll: (keys: readonly string[]) => void;
  clear: () => void;
};

/** The rows selected among `keys` (a row gone from the table leaves the selection). */
export function useRowSelection(keys: readonly string[]): RowSelection {
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const present = useMemo(() => new Set(keys), [keys]);
  useEffect(() => {
    setSelected((current) => {
      const kept = [...current].filter((key) => present.has(key));
      return kept.length === current.size ? current : new Set(kept);
    });
  }, [present]);
  const toggle = useCallback(
    (key: string) =>
      setSelected((current) => {
        const next = new Set(current);
        if (next.has(key)) next.delete(key);
        else next.add(key);
        return next;
      }),
    []
  );
  const toggleAll = useCallback(
    (all: readonly string[]) =>
      setSelected((current) => (all.length > 0 && all.every((key) => current.has(key)) ? new Set() : new Set(all))),
    []
  );
  const clear = useCallback(() => setSelected(new Set()), []);
  return { selected, toggle, toggleAll, clear };
}

/** The name of an access level (None, Read, Write, Admin) in the page's language. */
export function useAccessLevelLabel(): (level: AccessLevel) => string {
  const t = useTranslations('access.kit.accessLevels');
  return useCallback((level: AccessLevel) => t(level), [t]);
}

/** The header's checkbox: every row shown selected, some (indeterminate), or none. */
export function SelectAllCell({
  selection,
  keys,
  noun,
  disabled = false,
}: {
  selection: RowSelection;
  keys: readonly string[];
  /** The row's name, translated ("feature"); without it the label names no kind of row. */
  noun?: string;
  disabled?: boolean;
}) {
  const t = useTranslations('access.kit.bulkAccess');
  const chosen = keys.filter((key) => selection.selected.has(key)).length;
  const all = keys.length > 0 && chosen === keys.length;
  // The settings' square checkbox, centred in its column.
  return (
    <th className="settings-select-cell" data-select-column="">
      <Checkbox
        aria-label={
          noun === undefined
            ? all
              ? t('selectNoneRows')
              : t('selectEveryRow')
            : all
              ? t('selectNone', { noun })
              : t('selectEvery', { noun })
        }
        checked={all}
        indeterminate={chosen > 0 && !all}
        disabled={disabled || keys.length === 0}
        data-action="select-all"
        onCheckedChange={() => selection.toggleAll(keys)}
      />
    </th>
  );
}

export function SelectRowCell({
  selection,
  rowKey,
  label,
  disabled = false,
}: {
  selection: RowSelection;
  rowKey: string;
  label: string;
  disabled?: boolean;
}) {
  const t = useTranslations('access.kit.bulkAccess');
  // A click on it selects the row, never opens it (a row that opens its page).
  return (
    <td className="settings-select-cell" onClick={(event) => event.stopPropagation()}>
      <Checkbox
        aria-label={t('selectRow', { label })}
        checked={selection.selected.has(rowKey)}
        disabled={disabled}
        data-select-row={rowKey}
        onCheckedChange={() => selection.toggle(rowKey)}
      />
    </td>
  );
}

/** "1 of the 3 features cannot take this level and stays as it is.", or null when all can.
 *  `noun` and `plural` are the caller's words, `change` what a row cannot take ("this level"). */
export function bulkSkipped(
  total: number,
  skipped: number,
  noun: string,
  change: string,
  plural: string
): Message | null {
  if (skipped === 0) return null;
  return msg('access.kit.bulkAccess.skipped', { skipped, total, noun: total === 1 ? noun : plural, change });
}

/** One choice of a batch bar: a level, or an action (Offer, Take back). */
export type BulkAction = {
  id: string;
  /** The button. */
  label: Text;
  /** The modal's question, for `count` rows ("Set access to Read for 3 features?"). */
  question: (count: number, plural: string) => Text;
  /** What the change does, said under the question. */
  detail?: (count: number) => Text;
  /** The modal's confirm button ("Set to Read", "Offer"). */
  confirm: Text;
};

/**
 * The two actions of a batch bar on an on/off column (Enabled, Offered, Shown...), in the page's
 * words: `on` (Enable, Offer, Show) and `off` (Disable, Take back, Hide). Ids `on` and `off`.
 */
export function onOffActions(words: { on: string; off: string }, detail?: (on: boolean, count: number) => Text): BulkAction[] {
  return (['on', 'off'] as const).map((id) => {
    const word = id === 'on' ? words.on : words.off;
    return {
      id,
      label: word,
      question: (count, plural) => msg('access.kit.bulkAccess.onOffQuestion', { word, count, noun: plural }),
      detail: detail ? (count) => detail(id === 'on', count) : undefined,
      confirm: word,
    };
  });
}

/**
 * While rows are selected: how many, the actions on them (`intro` before them), and Clear. An
 * action opens a modal that names the change; Confirm applies it (`onApply`) and clears the
 * selection.
 */
export function BulkBar({
  selection,
  noun,
  intro,
  actions,
  onApply,
  skippedFor,
  disabled = false,
  change,
  plural: pluralNoun,
}: {
  selection: RowSelection;
  /** Singular: "feature", "service", "module". */
  noun: string;
  /** Its plural, translated ("features"). */
  plural: string;
  intro?: string;
  actions: readonly BulkAction[];
  onApply: (id: string) => void | Promise<void>;
  /** How many of the selected rows the action does not fit (left as they are). */
  skippedFor?: (id: string) => number;
  disabled?: boolean;
  /** What a skipped row cannot take, in the modal: "this level" by default, "this change"... */
  change?: string;
}) {
  const t = useTranslations('access.kit.bulkAccess');
  const tc = useTranslations('common');
  const text = useText();
  const [asked, setAsked] = useState<BulkAction | null>(null);
  const count = selection.selected.size;
  if (count === 0) return null;
  const plural = count === 1 ? noun : pluralNoun;
  const skipped =
    asked && skippedFor ? bulkSkipped(count, skippedFor(asked.id), noun, change ?? t('thisLevel'), pluralNoun) : null;
  const description = asked
    ? [text(asked.detail?.(count) ?? msg('access.kit.bulkAccess.oneSave')), skipped ? text(skipped) : '']
        .filter(Boolean)
        .join(' ')
    : '';
  return (
    <div className="org-settings-general-draft" role="status" data-bulk-bar="">
      <p className="org-settings-general-draft-text">
        {t('selected', { count, noun: plural })}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        {intro ? <span className="text-xs text-muted-foreground">{intro}</span> : null}
        {actions.map((action) => (
          <button
            key={action.id}
            type="button"
            className="org-settings-users-secondary-button"
            data-level={action.id}
            data-bulk-action={action.id}
            disabled={disabled}
            onClick={() => setAsked(action)}
          >
            {text(action.label)}
          </button>
        ))}
        <button type="button" className="org-settings-general-draft-discard" onClick={selection.clear} disabled={disabled}>
          {t('clearSelection')}
        </button>
      </div>
      <Dialog
        open={asked !== null}
        onClose={() => setAsked(null)}
        size="sm"
        title={asked ? text(asked.question(count, plural)) : ''}
        description={description}
        data-bulk-confirm=""
        footer={
          <>
            <button type="button" className="org-settings-users-secondary-button" onClick={() => setAsked(null)}>
              {tc('cancel')}
            </button>
            <button
              type="button"
              className="org-settings-primary-button"
              onClick={() => {
                const action = asked;
                setAsked(null);
                if (!action) return;
                void Promise.resolve(onApply(action.id)).then(() => selection.clear());
              }}
            >
              {asked ? text(asked.confirm) : null}
            </button>
          </>
        }
      />
    </div>
  );
}

/** The batch bar of a table of access levels: set the selected rows to one level. */
export function BulkAccessBar({
  selection,
  noun,
  plural,
  levels,
  onApply,
  skippedFor,
  disabled = false,
}: {
  selection: RowSelection;
  noun: string;
  plural: string;
  levels: readonly AccessLevel[];
  onApply: (level: AccessLevel) => void | Promise<void>;
  skippedFor?: (level: AccessLevel) => number;
  disabled?: boolean;
}) {
  const t = useTranslations('access.kit.bulkAccess');
  const levelLabel = useAccessLevelLabel();
  const actions: BulkAction[] = levels.map((level) => ({
    id: level,
    label: levelLabel(level),
    question: (count, plural) => t('levelQuestion', { level: levelLabel(level), count, noun: plural }),
    detail: (count) => (level === 'none' ? t('levelDetailNone', { count }) : t('levelDetail')),
    confirm: t('setTo', { level: levelLabel(level) }),
  }));
  return (
    <BulkBar
      selection={selection}
      noun={noun}
      plural={plural}
      intro={t('setAccessTo')}
      actions={actions}
      onApply={(id) => onApply(id as AccessLevel)}
      skippedFor={skippedFor ? (id) => skippedFor(id as AccessLevel) : undefined}
      disabled={disabled}
    />
  );
}
