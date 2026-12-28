'use client';

import { useEffect, useMemo, useState } from 'react';
import { Package } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { authFetch } from '@/stores/auth';
import { Card } from '@/components/ui/card';
import { SearchBox } from '@/components/ui/search-box';

export type CatalogOption = { id: string; label: string; kind: string };

export type InstanceCatalog = {
  agents: CatalogOption[];
  apps: CatalogOption[];
  ontologies: CatalogOption[];
  map_feeds: CatalogOption[];
  basemaps: CatalogOption[];
};

export type CatalogSeedDraft = {
  default_agent?: string;
  agents?: string[];
  apps?: string[];
  ontologies?: string[];
  maps?: { feeds?: string[]; basemaps?: { custom?: string[] } };
};

function matchesInstanceQuery(option: CatalogOption, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return (
    option.label.toLowerCase().includes(q) ||
    option.id.toLowerCase().includes(q) ||
    option.kind.toLowerCase().includes(q)
  );
}

/** A list of the catalog, named by `settings.organization.workspaces.instances.kinds.<kind>`. */
type InstanceKind = 'agents' | 'apps' | 'ontologies' | 'mapFeeds' | 'basemaps';

function InstanceChecklist({
  kind,
  options,
  selected,
  onChange,
  disabled,
  searchPlaceholder,
}: {
  kind: InstanceKind;
  options: CatalogOption[];
  selected: Set<string>;
  onChange: (next: Set<string>) => void;
  disabled?: boolean;
  searchPlaceholder?: string;
}) {
  const [query, setQuery] = useState('');
  const visible = useMemo(
    () => options.filter((option) => matchesInstanceQuery(option, query)),
    [options, query]
  );
  const q = query.trim();
  const t = useTranslations('settings.organization.workspaces.instances');
  const title = t(`kinds.${kind}`);
  const lower = t(`kindsLower.${kind}`);
  const searchLabel = t('searchLabel', { kind: lower });

  if (!options.length) {
    return (
      <p className="text-sm text-muted-foreground">
        {t('emptyKind', { kind: lower })}
      </p>
    );
  }
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium text-foreground">
        {title}
        {q && (
          <span className="ms-2 font-normal text-muted-foreground">
            {t('count', { shown: visible.length, total: options.length })}
          </span>
        )}
      </p>
      <SearchBox
        value={query}
        onChange={setQuery}
        placeholder={searchPlaceholder ?? t('searchPlaceholder', { kind: lower })}
        disabled={disabled}
        label={searchLabel}
      />
      <div className="max-h-48 space-y-1 overflow-y-auto rounded border border-border p-2">
        {visible.length === 0 && q ? (
          <p className="px-1 py-2 text-sm text-muted-foreground">{t('noMatch', { kind: lower })}</p>
        ) : null}
        {visible.map((option) => {
          const checked = selected.has(option.id);
          return (
            <label
              key={option.id}
              className="flex cursor-pointer items-start gap-2 text-sm text-foreground"
            >
              <input
                type="checkbox"
                checked={checked}
                disabled={disabled}
                onChange={() => {
                  const next = new Set(selected);
                  if (checked) next.delete(option.id);
                  else next.add(option.id);
                  onChange(next);
                }}
              />
              <span className="break-all">{option.label}</span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

export function WorkspaceInstancesSection({
  orgId,
  draft,
  onDraftChange,
  disabled,
}: {
  orgId: string;
  draft: CatalogSeedDraft;
  onDraftChange: (draft: CatalogSeedDraft) => void;
  disabled?: boolean;
}) {
  const t = useTranslations('settings.organization.workspaces.instances');
  const tc = useTranslations('common');
  const [catalog, setCatalog] = useState<InstanceCatalog | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    void authFetch(`/api/organizations/${orgId}/workspace-seed-catalog`)
      .then(async (res) => {
        if (cancelled) return;
        if (!res.ok) {
          setFailed(true);
          return;
        }
        setCatalog(await res.json());
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [orgId]);

  const agentSet = useMemo(() => new Set(draft.agents || []), [draft.agents]);
  const appSet = useMemo(() => new Set(draft.apps || []), [draft.apps]);
  const ontologySet = useMemo(() => new Set(draft.ontologies || []), [draft.ontologies]);
  const mapFeedSet = useMemo(
    () => new Set(draft.maps?.feeds || []),
    [draft.maps?.feeds]
  );
  const basemapSet = useMemo(
    () => new Set(draft.maps?.basemaps?.custom || []),
    [draft.maps?.basemaps?.custom]
  );

  const defaultAgentOptions = useMemo(
    () => (draft.agents?.length ? draft.agents : []),
    [draft.agents]
  );

  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          <Package size={16} className="text-muted-foreground" />
          {tc('instances')}
        </span>
      }
      description={t('description')}
    >
      {failed ? (
        <p className="text-sm text-muted-foreground">
          {t('loadFailed')}
        </p>
      ) : !catalog ? (
        <p className="text-sm text-muted-foreground">{t('loading')}</p>
      ) : (
        <div className="space-y-6">
          <InstanceChecklist
            kind="agents"
            options={catalog.agents}
            selected={agentSet}
            disabled={disabled}
            onChange={(next) =>
              onDraftChange({
                ...draft,
                agents: [...next],
                default_agent:
                  draft.default_agent && next.has(draft.default_agent)
                    ? draft.default_agent
                    : [...next][0],
              })
            }
          />
          {defaultAgentOptions.length > 0 && (
            <div className="account-profile-field">
              <label className="account-profile-field-label" htmlFor="default-agent">
                {t('defaultAgent')}
              </label>
              <select
                id="default-agent"
                className="account-profile-field-input"
                disabled={disabled}
                value={draft.default_agent || defaultAgentOptions[0]}
                onChange={(event) =>
                  onDraftChange({ ...draft, default_agent: event.target.value })
                }
              >
                {defaultAgentOptions.map((ref) => (
                  <option key={ref} value={ref}>
                    {ref}
                  </option>
                ))}
              </select>
            </div>
          )}
          <InstanceChecklist
            kind="apps"
            options={catalog.apps}
            selected={appSet}
            disabled={disabled}
            onChange={(next) => onDraftChange({ ...draft, apps: [...next] })}
          />
          <InstanceChecklist
            kind="ontologies"
            options={catalog.ontologies}
            selected={ontologySet}
            disabled={disabled}
            onChange={(next) => onDraftChange({ ...draft, ontologies: [...next] })}
          />
          <InstanceChecklist
            kind="mapFeeds"
            options={catalog.map_feeds}
            selected={mapFeedSet}
            disabled={disabled}
            onChange={(next) =>
              onDraftChange({
                ...draft,
                maps: {
                  ...draft.maps,
                  feeds: [...next],
                  basemaps: draft.maps?.basemaps,
                },
              })
            }
          />
          <InstanceChecklist
            kind="basemaps"
            options={catalog.basemaps}
            selected={basemapSet}
            disabled={disabled}
            onChange={(next) =>
              onDraftChange({
                ...draft,
                maps: {
                  feeds: draft.maps?.feeds,
                  basemaps: { custom: [...next] },
                },
              })
            }
          />
        </div>
      )}
    </Card>
  );
}

export function catalogSeedPayload(draft: CatalogSeedDraft): CatalogSeedDraft | null {
  const hasAgents = (draft.agents?.length ?? 0) > 0;
  const hasApps = (draft.apps?.length ?? 0) > 0;
  const hasOntologies = (draft.ontologies?.length ?? 0) > 0;
  const hasMaps =
    (draft.maps?.feeds?.length ?? 0) > 0 || (draft.maps?.basemaps?.custom?.length ?? 0) > 0;
  if (!hasAgents && !hasApps && !hasOntologies && !hasMaps) return null;
  return {
    ...(hasAgents
      ? {
          agents: draft.agents,
          default_agent: draft.default_agent || draft.agents?.[0],
        }
      : {}),
    ...(hasApps ? { apps: draft.apps } : {}),
    ...(hasOntologies ? { ontologies: draft.ontologies } : {}),
    ...(hasMaps ? { maps: draft.maps } : {}),
  };
}
