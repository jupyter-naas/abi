'use client';

import { useCallback, useEffect, useState } from 'react';
import { Card } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { mapsPermissionsApi, type MapsAccessMode, type MapsItemKind, type MapsKindMode } from '../lib/permissions-api';

const KINDS: { kind: MapsItemKind; plural: string }[] = [
  { kind: 'layout', plural: 'feeds' },
  { kind: 'basemap', plural: 'basemaps' },
];

/** What a kind's choice says: every deployment item, or how many are named. */
export function modeSummary(mode: MapsKindMode, plural: string): string {
  if (mode.every) return `Every ${plural.slice(0, -1)} of the deployment, the ones added later too`;
  return `${mode.used.length} of ${mode.seeds.length} ${plural} of the deployment, by name: one added later is not given`;
}

/**
 * Settings › Maps › Access (#1935): per kind, whether the workspace is given every deployment
 * feed (or basemap), the ones the deployment adds later too, or names the ones it uses now.
 * Naming narrows: a workspace admin may. Every one is giving: the platform admin's (IAM says so
 * on save). Not shown while the workspace's access policy is no allow-list (409).
 */
export function MapsAccessModePanel({ workspaceId, canEdit }: { workspaceId: string; canEdit: boolean }) {
  const [mode, setMode] = useState<MapsAccessMode | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    if (!canEdit || !workspaceId) return;
    try {
      setMode(await mapsPermissionsApi.mode(workspaceId));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not read the Maps access');
    }
  }, [workspaceId, canEdit]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!canEdit || (!mode && !error)) return null;

  const change = async (kind: MapsItemKind, every: boolean) => {
    setSaving(true);
    try {
      setMode(await mapsPermissionsApi.setMode(workspaceId, kind, every));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not save');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card
      title="Access"
      description="Whether this workspace is given every feed and basemap of the deployment, the ones it adds later too, or only those it uses now, by name. Naming narrows the workspace; giving every one back is the platform admin's."
    >
      {error && (
        <Notice tone="error">
          <span role="alert">{error}</span>
        </Notice>
      )}
      {mode && (
        <div className="space-y-3" data-maps-access-mode="">
          {KINDS.map(({ kind, plural }) => (
            <fieldset key={kind} className="space-y-1" data-mode-kind={kind}>
              <legend className="text-sm font-medium text-foreground">{plural[0].toUpperCase() + plural.slice(1)}</legend>
              {[true, false].map((every) => (
                <label key={String(every)} className="flex items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name={`maps-mode-${kind}`}
                    checked={mode[kind].every === every}
                    disabled={saving}
                    data-mode={every ? 'every' : 'named'}
                    onChange={() => void change(kind, every)}
                  />
                  {every ? `Every ${plural.slice(0, -1)}, the ones added later too` : `Only those used now, by name`}
                </label>
              ))}
              <p className="text-xs text-muted-foreground" data-mode-summary={kind}>
                {modeSummary(mode[kind], plural)}
              </p>
            </fieldset>
          ))}
        </div>
      )}
    </Card>
  );
}
