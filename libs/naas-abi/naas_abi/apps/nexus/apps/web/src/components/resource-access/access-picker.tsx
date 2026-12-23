'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Building2, Lock } from 'lucide-react';
import { Checkbox } from '@/components/ui/checkbox';
import { getApiUrl } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import {
  DEFAULT_LEVELS,
  accessOf,
  accessOptionsOf,
  withAccess,
  type AccessLevel,
  type AccessLevels,
  type AccessOption,
  type AccessOptions,
  type AccessTarget,
  type AccessTargetKind,
} from './access-picker-model';

export type { AccessLevel, AccessLevels, AccessOption, AccessOptions, AccessTarget };

/** What a resource kind is given as (`nexus:resource_access/<kind>`), the targets route's. */
export type ResourceAccessKind = 'graphs' | 'ontologies';

/**
 * The choices of a create form's Access section, as the server decides them for the caller:
 * the workspace (locked), the other workspaces they administer, the organization for its admins.
 * Null while loading or when they could not be read (the resource is then its workspace's alone).
 */
export function useAccessOptions(workspaceId: string, kind: ResourceAccessKind, enabled = true) {
  const [options, setOptions] = useState<AccessOptions | null>(null);
  const [loading, setLoading] = useState(enabled);
  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }
    let live = true;
    setLoading(true);
    const url = `${getApiUrl()}/api/workspaces/${encodeURIComponent(workspaceId)}/resource-access/${kind}/targets`;
    authFetch(url)
      .then(async (res) => (res.ok ? accessOptionsOf(await res.json(), workspaceId) : null))
      .catch(() => null)
      .then((found) => {
        if (!live) return;
        setOptions(found);
        setLoading(false);
      });
    return () => {
      live = false;
    };
  }, [workspaceId, kind, enabled]);
  return { options, loading };
}

function LevelSelect({
  label,
  value,
  levels,
  disabled,
  onChange,
}: {
  label: string;
  value: AccessLevel;
  levels: readonly AccessLevel[];
  disabled?: boolean;
  onChange: (level: AccessLevel) => void;
}) {
  const t = useTranslations('access.picker.levels');
  if (levels.length < 2)
    return <span className="text-xs text-muted-foreground">{t(value)}</span>;
  return (
    <select
      aria-label={label}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value as AccessLevel)}
      className="rounded border border-input bg-background px-2 py-1 text-xs outline-none focus:ring-1 focus:ring-primary disabled:opacity-50"
    >
      {levels.map((level) => (
        <option key={level} value={level}>
          {t(level)}
        </option>
      ))}
    </select>
  );
}

/**
 * The "Access" section of a create form, for any resource made in a workspace (a graph, an
 * ontology): the creating workspace always holds it (locked), and the caller may also give it to
 * the other workspaces they administer and, as an organization admin, to the organization.
 * Controlled: `value` is the targets picked, sent as the create route's `access`.
 */
export function ResourceAccessPicker({
  options,
  loading = false,
  value,
  onChange,
  levels = DEFAULT_LEVELS,
  ownLevel = 'write',
  noun: nounProp,
  disabled = false,
}: {
  options: AccessOptions | null;
  loading?: boolean;
  value: readonly AccessTarget[];
  onChange: (next: AccessTarget[]) => void;
  /** The levels offered to each kind of target; the first is given when one is ticked. */
  levels?: AccessLevels;
  /** What the creating workspace holds (shown, never changed). */
  ownLevel?: AccessLevel;
  /** What is made, for the words ("graph", "ontology"). */
  noun?: string;
  disabled?: boolean;
}) {
  const t = useTranslations('access.picker');
  const tc = useTranslations('common');
  const noun = nounProp ?? t('resource');
  const toggle = (kind: AccessTargetKind, id: string, on: boolean) =>
    onChange(withAccess(value, kind, id, on ? levels[kind][0] : null));
  const setLevel = (kind: AccessTargetKind, id: string, level: AccessLevel) =>
    onChange(withAccess(value, kind, id, level));

  const row = (kind: AccessTargetKind, option: AccessOption, label: string) => {
    const access = accessOf(value, kind, option.id);
    return (
      <li
        key={`${kind}:${option.id}`}
        className="flex items-center justify-between gap-3 px-3 py-2"
        data-access-row={`${kind}:${option.id}`}
      >
        <Checkbox
          checked={access !== null}
          disabled={disabled}
          onCheckedChange={(on) => toggle(kind, option.id, on)}
          aria-label={t('giveAccess', { label })}
          label={
            <span className="flex min-w-0 flex-col">
              <span dir="auto" className="truncate own-direction">{label}</span>
              {option.detail && <span dir="auto" className="truncate text-xs text-muted-foreground own-direction">{option.detail}</span>}
            </span>
          }
        />
        {access !== null && (
          <LevelSelect
            label={t('accessFor', { label })}
            value={access}
            levels={levels[kind]}
            disabled={disabled}
            onChange={(level) => setLevel(kind, option.id, level)}
          />
        )}
      </li>
    );
  };

  const others = options?.workspaces ?? [];
  const organization = options?.organization ?? null;
  return (
    <fieldset className="space-y-2" data-resource-access-picker="" disabled={disabled}>
      <legend className="mb-2 block text-sm font-medium">{tc('access')}</legend>
      <ul className="divide-y divide-border rounded-lg border">
        <li className="flex items-center justify-between gap-3 px-3 py-2" data-access-row="workspace:own" data-locked="">
          <Checkbox
            checked
            disabled
            aria-label={t('ownAlways')}
            title={t('ownTitle', { noun })}
            label={
              <span className="flex items-center gap-1.5">
                {options?.workspace.name ?? tc('thisWorkspace')}
                <span className="text-xs text-muted-foreground">{t('thisWorkspaceTag')}</span>
                <Lock size={12} className="text-muted-foreground" aria-hidden />
              </span>
            }
          />
          <span className="text-xs text-muted-foreground">{t(`levels.${ownLevel}`)}</span>
        </li>
        {organization &&
          row('organization', organization, t('everyoneIn', { name: organization.name }))}
        {others.map((workspace) => row('workspace', workspace, workspace.name))}
      </ul>
      {loading ? (
        <p className="text-xs text-muted-foreground" role="status">
          {t('loading')}
        </p>
      ) : (
        !organization &&
        others.length === 0 && (
          <p className="text-xs text-muted-foreground" data-access-none="">
            {t('onlyThis')}
          </p>
        )
      )}
      {organization && accessOf(value, 'organization', organization.id) && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Building2 size={12} aria-hidden />
          {t('orgReads', { name: organization.name, noun })}
        </p>
      )}
    </fieldset>
  );
}
