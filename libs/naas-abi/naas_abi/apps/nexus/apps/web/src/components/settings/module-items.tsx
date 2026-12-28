'use client';

/**
 * The Enabled column of the pages under Features that list module items (Agents, Apps,
 * Workflows), its batch bar and what a save said: a table of switches, each change saved at once
 * into the policy picked atop the page, the rows selected enabled or disabled together,
 * asked first. The items come from `useModuleItems`.
 */
import { StatusLine } from '@/components/ui/status-line';
import { useMemo, type MouseEvent } from 'react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { AlertCircle } from 'lucide-react';
import { Checkbox } from '@/components/ui/checkbox';
import { Notice } from '@/components/ui/notice';
import { BulkBar, onOffActions, type RowSelection } from '@/components/settings/bulk-access';
import { UnnarrowedNotice, noAccessPolicyText } from '@/components/settings/unnarrowed-notice';
import { moduleItemKey, type ModuleItem } from './module-items-model';
import type { ModuleItems } from './use-module-items';

/** The batch actions: enable the items selected, or disable them. */
export function useEnableActions() {
  const t = useTranslations('settings.workspace.shared.moduleItems');
  return useMemo(
    () => onOffActions({ on: t('enable'), off: t('disable') }, (on) => (on ? t('onDetail') : t('offDetail'))),
    [t]
  );
}

const stop = (event: MouseEvent) => event.stopPropagation();

/** What a save did, why it failed, and whether the policy may change here. */
export function ModuleItemsStatus({ state }: { state: ModuleItems }) {
  const t = useTranslations('settings.workspace.shared.moduleItems');
  const text = useText();
  const edited = state.offer?.policy ?? state.offer?.access_policy ?? null;
  return (
    <>
      {state.error && (
        <Notice tone="error" icon={<AlertCircle size={14} />}>
          {state.error}
        </Notice>
      )}
      <StatusLine marker="module-items-notice">{state.notice}</StatusLine>
      {state.offer && !state.allowList ? (
        <UnnarrowedNotice policy={edited?.name} />
      ) : state.offer && !state.editable ? (
        <Notice tone="info">
          {edited ? t('readOnly', { name: edited.name }) : text(noAccessPolicyText(state.target))}
        </Notice>
      ) : null}
    </>
  );
}

/**
 * A row's Enabled cell: its item's checkbox, saved at once. What the workspace builds itself
 * (`builtHere`) is always enabled, without one; a row no module item answers to is usable, and
 * cannot be changed here.
 */
export function EnabledCell({
  state,
  item,
  label,
  builtHere = false,
}: {
  state: ModuleItems;
  item: ModuleItem | null;
  /** The row's name, as the notice says it. */
  label: string;
  builtHere?: boolean;
}) {
  const t = useTranslations('settings.workspace.shared.moduleItems');
  if (builtHere) {
    return (
      <td data-field="enabled" onClick={stop}>
        <span className="text-xs text-muted-foreground" data-enabled-always="">
          {t('alwaysEnabled')}
        </span>
      </td>
    );
  }
  if (!item) {
    return (
      <td data-field="enabled" onClick={stop}>
        {state.ready ? (
          <Checkbox
            checked
            disabled
            aria-label={t('isEnabled', { label })}
            title={t('notSet')}
            data-enabled=""
          />
        ) : null}
      </td>
    );
  }
  return (
    <td data-field="enabled" onClick={stop}>
      <Checkbox
        checked={item.offered}
        // Enabling needs the right to give its module here.
        disabled={!state.editable || state.saving || (!item.grantable && !item.offered)}
        aria-label={t('enableItem', { label })}
        data-enabled={moduleItemKey(item)}
        onCheckedChange={(on) => void state.setEnabled([item], on, () => t('savedOne', { label, on: String(on) }))}
      />
    </td>
  );
}

/** The batch bar: enable or disable the items selected (`moduleItemKey`s), in one save. */
export function EnableBulkBar({
  state,
  selection,
  noun,
  plural,
}: {
  state: ModuleItems;
  selection: RowSelection;
  noun: string;
  plural: string;
}) {
  const t = useTranslations('settings.workspace.shared.moduleItems');
  const actions = useEnableActions();
  const targets = () =>
    [...selection.selected].map((key) => state.byKey.get(key)).filter((item): item is ModuleItem => !!item);
  // A policy that narrows nothing switches no item: no batch either.
  if (!state.allowList) return null;
  return (
    <BulkBar
      selection={selection}
      noun={noun}
      plural={plural}
      actions={actions}
      onApply={(id) => {
        const on = id === 'on';
        return state.setEnabled(targets(), on, (count) => t('savedMany', { count, noun: count === 1 ? noun : plural, on: String(on) }));
      }}
      // Enabling an item needs the right to give its module here.
      skippedFor={(id) => (id === 'on' ? targets().filter((item) => !item.offered && !item.grantable).length : 0)}
      change={t('thisChange')}
      disabled={!state.editable || state.saving}
    />
  );
}
