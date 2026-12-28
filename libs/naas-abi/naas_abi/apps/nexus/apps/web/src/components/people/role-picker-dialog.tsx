'use client';

import { useEffect, useMemo, useState } from 'react';
import { Search } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { failureText } from '@/lib/invitations';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import type { RoleOption } from '@/lib/member-roles';

/** What a group or policy is, under its name in a person's Role (shown with `useText`). */
export function roleHint(option: RoleOption): Message | null {
  if (option.workspace) {
    return msg(option.administers ? 'people.rolePicker.hints.administersWorkspace' : 'people.rolePicker.hints.worksInWorkspace');
  }
  if (option.kind === 'level') return msg('people.rolePicker.hints.level');
  if (option.kind === 'own') return msg('people.rolePicker.hints.own');
  if (option.kind === 'admins') return msg('people.rolePicker.hints.admins');
  return null;
}

/**
 * Add groups or policies to a person (Users › a person › Groups or Policies, the add button):
 * the ones they may be given, searched by name, one or several picked. A level replaces the
 * other one, so picking Members unpicks Viewers. `problemOf` says why the pick cannot be added
 * (what the API would refuse); a refusal of `onAdd` is said in the dialog.
 */
export function RolePickerDialog({
  open,
  title,
  options,
  onClose,
  onAdd,
  problemOf,
}: {
  open: boolean;
  title: string;
  options: RoleOption[];
  onClose: () => void;
  onAdd: (picked: RoleOption[]) => Promise<void>;
  problemOf?: (picked: RoleOption[]) => Text | null;
}) {
  const t = useTranslations('people.rolePicker');
  const tc = useTranslations('common');
  const text = useText();
  const [query, setQuery] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Text>('');

  useEffect(() => {
    if (!open) return;
    setQuery('');
    setPicked([]);
    setError('');
    setBusy(false);
  }, [open]);

  const shown = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return options.filter((o) => words.every((w) => o.name.toLowerCase().includes(w)));
  }, [options, query]);
  const chosen = options.filter((o) => picked.includes(o.id));
  const problem = chosen.length > 0 ? (problemOf?.(chosen) ?? null) : null;

  const toggle = (option: RoleOption, on: boolean) => {
    setError('');
    setPicked((current) => {
      if (!on) return current.filter((id) => id !== option.id);
      const levels = new Set(options.filter((o) => o.kind === 'level').map((o) => o.id));
      const kept = option.kind === 'level' ? current.filter((id) => !levels.has(id)) : current;
      return [...kept, option.id];
    });
  };

  const add = async () => {
    setBusy(true);
    setError('');
    try {
      await onAdd(chosen);
    } catch (e) {
      setError(failureText(e, msg('people.rolePicker.addFailed')));
      setBusy(false);
    }
  };

  return (
    <Dialog
      open={open}
      title={title}
      onClose={onClose}
      data-role-picker=""
      footer={
        <>
          <Button variant="secondary" size="sm" onClick={onClose} disabled={busy}>
            {tc('cancel')}
          </Button>
          <Button size="sm" onClick={() => void add()} disabled={chosen.length === 0 || !!problem || busy} data-action="add-picked">
            {busy ? t('adding') : chosen.length > 1 ? t('addCount', { count: chosen.length }) : tc('add')}
          </Button>
        </>
      }
    >
      <div className="relative">
        <Search size={14} className="pointer-events-none absolute start-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
        <Input
          autoFocus
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t('searchPlaceholder')}
          aria-label={tc('search')}
          className="h-9 ps-8"
          data-field="role-search"
        />
      </div>
      <ul className="max-h-72 overflow-y-auto border border-border" data-role-options="">
        {shown.length === 0 && (
          <li className="px-3 py-4 text-sm text-muted-foreground">
            {options.length === 0 ? t('nothingMore') : t('nothingMatches')}
          </li>
        )}
        {shown.map((option) => {
          const hint = roleHint(option);
          return (
            <li key={option.id} className="border-b border-border last:border-b-0" data-role-option={option.id}>
              <label className="flex cursor-pointer items-start gap-3 px-3 py-2 hover:bg-muted/50">
                <Checkbox
                  checked={picked.includes(option.id)}
                  onCheckedChange={(on) => toggle(option, on)}
                  aria-label={option.name}
                  disabled={busy}
                  className="mt-0.5"
                />
                <span className="min-w-0">
                  <span dir="auto" className="block truncate text-sm text-foreground own-direction">{option.name}</span>
                  {hint && <span className="block text-xs text-muted-foreground">{text(hint)}</span>}
                </span>
              </label>
            </li>
          );
        })}
      </ul>
      {(problem || error) && (
        <p className="text-xs text-destructive" role="alert" data-role-problem="">
          {text(error || problem)}
        </p>
      )}
    </Dialog>
  );
}
