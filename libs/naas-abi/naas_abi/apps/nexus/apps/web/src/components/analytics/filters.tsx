'use client';

import { useTranslations } from 'next-intl';
import { useId, useMemo, useState, type ReactNode } from 'react';
import { Building2, ChevronDown, Layers, Search, Users, X, type LucideIcon } from 'lucide-react';
import { useDismiss } from '@/hooks/use-dismiss';
import { cn } from '@/lib/utils';
import { Avatar } from './avatar';
import { ALL } from './scope';
import type { OrganizationsDirectoryEntry, UsersDirectoryEntry, WorkspacesDirectoryEntry } from './types';

const triggerClass = (active: boolean) =>
  cn(
    'flex h-9 max-w-[260px] items-center gap-2 border border-border bg-card ps-3 pe-2.5 text-sm text-foreground transition-colors',
    'hover:border-foreground/20 hover:bg-muted/40',
    active && 'border-primary bg-primary/5'
  );

const optionClass = (active: boolean) =>
  cn(
    'flex w-full items-center gap-2 px-2.5 py-2 text-start text-sm text-foreground transition-colors hover:bg-muted',
    active && 'bg-primary/10 text-primary'
  );

export interface FilterOption {
  id: string;
  label: string;
  /** Shown before the label (the user's avatar). */
  leading?: ReactNode;
  /** Shown after the label, muted, and searched too (a workspace's organization). */
  detail?: string;
}

/** A filter with a search box: "All …" or one of `options`, sorted by label. */
export function SearchableFilter({
  value,
  onChange,
  options,
  icon: Icon,
  allLabel,
  searchPlaceholder,
  clearLabel,
}: {
  value: string;
  onChange: (id: string) => void;
  options: FilterOption[];
  icon: LucideIcon;
  allLabel: string;
  searchPlaceholder: string;
  clearLabel: string;
}) {
  const t = useTranslations('analytics.filters');
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const { ref, triggerRef } = useDismiss(open, setOpen);
  const panelId = useId();

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const sorted = [...options].sort((a, b) => a.label.localeCompare(b.label));
    return q ? sorted.filter((o) => `${o.label} ${o.detail ?? ''}`.toLowerCase().includes(q)) : sorted;
  }, [query, options]);

  const selected = options.find((o) => o.id === value);
  const picked = value !== ALL;
  const label = picked ? (selected?.label ?? value) : allLabel;

  const pick = (id: string) => {
    onChange(id);
    setOpen(false);
    setQuery('');
    triggerRef.current?.focus();
  };

  return (
    <div ref={ref} className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={triggerClass(picked)}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
      >
        <Icon size={14} className="flex-shrink-0 text-muted-foreground" />
        <span dir="auto" className="truncate font-medium own-direction">{label}</span>
        <ChevronDown size={14} className="flex-shrink-0 text-muted-foreground" />
      </button>
      {picked && (
        <button
          type="button"
          onClick={() => onChange(ALL)}
          className="absolute -end-2 -top-2 flex h-4 w-4 items-center justify-center rounded-full border border-border bg-card text-muted-foreground hover:text-foreground"
          aria-label={clearLabel}
          title={allLabel}
        >
          <X size={10} />
        </button>
      )}

      {open && (
        <div
          id={panelId}
          role="dialog"
          aria-label={t('dialog', { label: allLabel })}
          className="absolute start-0 top-full z-50 mt-1.5 w-72 border border-border bg-popover p-1.5 text-popover-foreground shadow-lg"
        >
          <div className="relative">
            <Search size={13} className="absolute start-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
            <input
              autoFocus
              aria-label={searchPlaceholder.replace(/…$/, '')}
              placeholder={searchPlaceholder}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="h-9 w-full border border-input bg-background ps-8 pe-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30"
            />
          </div>
          <div className="mt-1.5 max-h-64 overflow-y-auto">
            <button type="button" onClick={() => pick(ALL)} className={cn(optionClass(!picked), 'justify-between')}>
              <span className="font-medium">{allLabel}</span>
              <span className="text-xs text-muted-foreground">{options.length}</span>
            </button>
            <div className="my-1 border-t border-border/50" />
            {filtered.length === 0 && <p className="px-2.5 py-2 text-sm text-muted-foreground">{t('noMatches')}</p>}
            {filtered.map((o) => (
              <button key={o.id} type="button" onClick={() => pick(o.id)} className={optionClass(value === o.id)}>
                {o.leading}
                <span dir="auto" className="truncate own-direction">{o.label}</span>
                {o.detail && (
                  <span className="ms-auto max-w-[45%] flex-shrink-0 truncate text-xs text-muted-foreground">{o.detail}</span>
                )}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/** The user filter: the scope's members only (its `directory`), keyed by `user_id`. */
export function UserFilter({
  value,
  onChange,
  users,
}: {
  value: string;
  onChange: (userId: string) => void;
  users: UsersDirectoryEntry[];
}) {
  const t = useTranslations('analytics.filters');
  const options = useMemo(
    () => users.map((u) => ({ id: u.user_id, label: u.user_email, leading: <Avatar email={u.user_email} /> })),
    [users]
  );
  return (
    <SearchableFilter
      value={value}
      onChange={onChange}
      options={options}
      icon={Users}
      allLabel={t('allUsers')}
      searchPlaceholder={t('searchUsers')}
      clearLabel={t('clearUser')}
    />
  );
}

/** The organization filter (platform scope only): every organization. */
export function OrganizationFilter({
  value,
  onChange,
  organizations,
}: {
  value: string;
  onChange: (organizationId: string) => void;
  organizations: OrganizationsDirectoryEntry[];
}) {
  const t = useTranslations('analytics.filters');
  const options = useMemo(
    () => organizations.map((o) => ({ id: o.organization_id, label: o.organization_name })),
    [organizations]
  );
  return (
    <SearchableFilter
      value={value}
      onChange={onChange}
      options={options}
      icon={Building2}
      allLabel={t('allOrganizations')}
      searchPlaceholder={t('searchOrganizations')}
      clearLabel={t('clearOrganization')}
    />
  );
}

/** The workspace filter (organization and platform scopes): the scope's workspaces, each with
 *  its organization when `organizations` are given (two may have a workspace of one name). */
export function WorkspaceFilter({
  value,
  onChange,
  workspaces,
  organizations,
}: {
  value: string;
  onChange: (workspaceId: string) => void;
  workspaces: WorkspacesDirectoryEntry[];
  organizations?: OrganizationsDirectoryEntry[];
}) {
  const t = useTranslations('analytics.filters');
  const options = useMemo(
    () => {
      const names = new Map(organizations?.map((o) => [o.organization_id, o.organization_name]));
      return workspaces.map((w) => ({
        id: w.workspace_id,
        label: w.workspace_name,
        detail: names.get(w.organization_id ?? ''),
      }));
    },
    [workspaces, organizations]
  );
  return (
    <SearchableFilter
      value={value}
      onChange={onChange}
      options={options}
      icon={Layers}
      allLabel={t('allWorkspaces')}
      searchPlaceholder={t('searchWorkspaces')}
      clearLabel={t('clearWorkspace')}
    />
  );
}
