'use client';

import { useCallback, useEffect, useState } from 'react';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { Card } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { mapsPermissionsApi, type MapsAccessMode, type MapsItemKind, type MapsKindMode } from '../lib/permissions-api';

const KINDS: MapsItemKind[] = ['layout', 'basemap'];

/** What a kind's choice says: every deployment item, or how many are named. */
export function modeSummary(mode: MapsKindMode, kind: MapsItemKind): Message {
  if (mode.every) return msg(`maps.accessMode.${kind}.summaryEvery`);
  return msg(`maps.accessMode.${kind}.summaryNamed`, { used: mode.used.length, total: mode.seeds.length });
}

/**
 * Settings › Maps › Access (#1935): per kind, whether the workspace is given every deployment
 * feed (or basemap), the ones the deployment adds later too, or names the ones it uses now.
 * Naming narrows: a workspace admin may. Every one is giving: the platform admin's (IAM says so
 * on save). Not shown while the workspace's access policy is no allow-list (409).
 */
export function MapsAccessModePanel({ workspaceId, canEdit }: { workspaceId: string; canEdit: boolean }) {
  const [mode, setMode] = useState<MapsAccessMode | null>(null);
  const [error, setError] = useState<Text | null>(null);
  const [saving, setSaving] = useState(false);
  const text = useText();

  const load = useCallback(async () => {
    if (!canEdit || !workspaceId) return;
    try {
      setMode(await mapsPermissionsApi.mode(workspaceId));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : msg('maps.accessMode.readFailed'));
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
      setError(e instanceof Error ? e.message : msg('maps.accessMode.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card
      title={text(msg('maps.accessMode.title'))}
      description={text(msg('maps.accessMode.description'))}
    >
      {error && (
        <Notice tone="error">
          <span role="alert">{text(error)}</span>
        </Notice>
      )}
      {mode && (
        <div className="space-y-3" data-maps-access-mode="">
          {KINDS.map((kind) => (
            <fieldset key={kind} className="space-y-1" data-mode-kind={kind}>
              <legend className="text-sm font-medium text-foreground">{text(msg(`maps.accessMode.${kind}.legend`))}</legend>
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
                  {text(every ? msg(`maps.accessMode.${kind}.every`) : msg('maps.accessMode.named'))}
                </label>
              ))}
              <p className="text-xs text-muted-foreground" data-mode-summary={kind}>
                {text(modeSummary(mode[kind], kind))}
              </p>
            </fieldset>
          ))}
        </div>
      )}
    </Card>
  );
}
