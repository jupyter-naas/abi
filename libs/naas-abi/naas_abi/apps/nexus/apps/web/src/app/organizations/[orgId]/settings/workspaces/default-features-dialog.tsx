'use client';

import { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { LoadError, Notice } from '@/components/ui/notice';
import { useText } from '@/i18n/message';
import { featureLabel } from '@/lib/feature-labels';
import { authFetch } from '@/stores/auth';

/** `GET|PUT /api/organizations/{id}/new-workspace-features`. */
interface NewWorkspaceFeatures {
  /** Every feature the organization may offer, and whether a new workspace starts with it. */
  features: { key: string; selected: boolean }[];
  /** The organization chose them; false: the configuration's, or every one. */
  custom: boolean;
}

const selectedOf = (data: NewWorkspaceFeatures) =>
  new Set(data.features.filter((feature) => feature.selected).map((feature) => feature.key));

/**
 * Default features (Organization Settings > Workspaces, #1936): the features a workspace of the
 * organization starts with, created here or added in the configuration. Mounted when opened.
 */
export function DefaultFeaturesDialog({ orgId, onClose }: { orgId: string; onClose: () => void }) {
  const t = useTranslations('settings.organization.workspaces.defaultFeatures');
  const tc = useTranslations('common');
  const text = useText();
  const url = `/api/organizations/${orgId}/new-workspace-features`;
  const [data, setData] = useState<NewWorkspaceFeatures | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);

  const show = useCallback((next: NewWorkspaceFeatures) => {
    setData(next);
    setSelected(selectedOf(next));
  }, []);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      const response = await authFetch(url);
      if (!response.ok) throw new Error();
      show(await response.json());
    } catch {
      setLoadFailed(true);
    }
  }, [url, show]);

  useEffect(() => {
    void load();
  }, [load]);

  /** `features` null: back to the configuration's, shown before closing. */
  const save = async (features: string[] | null) => {
    setSaving(true);
    setSaveFailed(false);
    try {
      const response = await authFetch(url, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ features }),
      });
      if (!response.ok) throw new Error();
      if (features) onClose();
      else show(await response.json());
    } catch {
      setSaveFailed(true);
    } finally {
      setSaving(false);
    }
  };

  const keys = data?.features.map((feature) => feature.key) ?? [];
  const all = keys.length > 0 && selected.size === keys.length;
  // Without a choice of its own, the organization can take the features shown as its choice.
  const canSave =
    !!data && (!data.custom || data.features.some((feature) => feature.selected !== selected.has(feature.key)));

  const toggle = (key: string, checked: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(key);
      else next.delete(key);
      return next;
    });

  return (
    <Dialog
      title={t('title')}
      description={t('description')}
      dismissible={!saving}
      onClose={onClose}
      footer={
        <>
          {data?.custom && (
            <Button
              variant="ghost"
              className="me-auto"
              title={t('resetHint')}
              onClick={() => void save(null)}
              disabled={saving}
            >
              {tc('reset')}
            </Button>
          )}
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            {tc('cancel')}
          </Button>
          <Button onClick={() => void save([...selected])} disabled={saving || !canSave}>
            {saving ? tc('saving') : tc('save')}
          </Button>
        </>
      }
    >
      {loadFailed ? (
        <LoadError onRetry={() => void load()}>{t('loadFailed')}</LoadError>
      ) : !data ? (
        <p className="text-sm text-muted-foreground">{tc('loading')}</p>
      ) : (
        <>
          <Checkbox
            label={tc('selectAll')}
            checked={all}
            indeterminate={selected.size > 0}
            disabled={saving}
            onCheckedChange={(checked) => setSelected(new Set(checked ? keys : []))}
          />
          <div className="grid grid-cols-2 gap-x-4 gap-y-3 border-t border-border pt-4">
            {keys.map((key) => (
              <Checkbox
                key={key}
                label={text(featureLabel(key))}
                checked={selected.has(key)}
                disabled={saving}
                onCheckedChange={(checked) => toggle(key, checked)}
              />
            ))}
          </div>
          {keys.includes('maps') && <p className="text-xs text-muted-foreground">{t('mapsHint')}</p>}
        </>
      )}
      {saveFailed && <Notice tone="error">{t('saveFailed')}</Notice>}
    </Dialog>
  );
}
