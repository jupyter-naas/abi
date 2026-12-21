'use client';

import { useEffect, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { OTHERS_GROUP } from '@/lib/workspace-picker';

/** Properties a bulk edit can set. Only the group for now; each is named by
 *  `settings.organization.workspaces.bulk.property.<id>` (and `propertyLower`). */
const BULK_PROPERTIES = ['workspace_group'] as const;
type BulkProperty = (typeof BULK_PROPERTIES)[number];

const GROUP_MAX_LENGTH = 100;

/**
 * Bulk edit (Organization Settings > Workspaces): pick a property, type its
 * new value, then confirm a warning before it is applied to every selected
 * workspace.
 */
export function BulkEditModal({
  open,
  count,
  groups,
  onClose,
  onApply,
}: {
  open: boolean;
  /** Number of selected workspaces. */
  count: number;
  /** Existing groups, suggested while typing. */
  groups: string[];
  onClose: () => void;
  /** Resolves when saved; rejects with the message to show. */
  onApply: (property: BulkProperty, value: string) => Promise<void>;
}) {
  const t = useTranslations('settings.organization.workspaces.bulk');
  const tc = useTranslations('common');
  const [property, setProperty] = useState<BulkProperty>('workspace_group');
  const [value, setValue] = useState('');
  const [confirming, setConfirming] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setProperty('workspace_group');
    setValue('');
    setConfirming(false);
    setSaving(false);
    setError('');
  }, [open]);

  const trimmed = value.trim();
  const label = t(`propertyLower.${property}`);

  const apply = async () => {
    setSaving(true);
    setError('');
    try {
      await onApply(property, trimmed);
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : t('failed'));
      setConfirming(false);
      setSaving(false);
    }
  };

  return (
    <Dialog
      open={open}
      title={t('title', { count })}
      description={t('description')}
      dismissible={!saving}
      onClose={onClose}
      footer={
        confirming ? (
          <>
            <Button variant="ghost" onClick={() => setConfirming(false)} disabled={saving}>
              {tc('back')}
            </Button>
            <Button onClick={() => void apply()} disabled={saving}>
              {saving ? t('applying') : t('confirm', { count })}
            </Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              {tc('cancel')}
            </Button>
            <Button onClick={() => setConfirming(true)} disabled={count === 0}>
              {t('validate')}
            </Button>
          </>
        )
      }
    >
      {confirming ? (
        <Notice tone="warning" icon={<AlertTriangle size={16} />}>
          {trimmed
            ? t.rich('set', { property: label, value: trimmed, count, strong: (chunks) => <strong>{chunks}</strong> })
            : t.rich('clear', { property: label, group: OTHERS_GROUP, count, strong: (chunks) => <strong>{chunks}</strong> })}{' '}
          {t('irreversible')}
        </Notice>
      ) : (
        <>
          <Field label={t('propertyLabel')} htmlFor="bulk-edit-property">
            <Select
              id="bulk-edit-property"
              value={property}
              onChange={(event) => setProperty(event.target.value as BulkProperty)}
            >
              {BULK_PROPERTIES.map((id) => (
                <option key={id} value={id}>
                  {t(`property.${id}`)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t('newValue', { property: label })} htmlFor="bulk-edit-value">
            <Input
              id="bulk-edit-value"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') setConfirming(true);
              }}
              list="bulk-edit-groups"
              maxLength={GROUP_MAX_LENGTH}
              placeholder={t('emptyPlaceholder', { group: OTHERS_GROUP })}
              data-autofocus
            />
            <datalist id="bulk-edit-groups">
              {groups.map((group) => (
                <option key={group} value={group} />
              ))}
            </datalist>
          </Field>
        </>
      )}
      {error && <Notice tone="error">{error}</Notice>}
    </Dialog>
  );
}
