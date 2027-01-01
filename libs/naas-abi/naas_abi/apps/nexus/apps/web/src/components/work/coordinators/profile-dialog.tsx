'use client';

import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { errorMessage } from '@/lib/work/api';
import type { Coordinator, CoordinatorRecipe } from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';

/** Its profile: the default of its kind (Settings › Coordinators), or an agent profile, model and effort. */
export function ProfileDialog({
  coordinator,
  title,
  profiles,
  onClose,
  onSave,
}: {
  coordinator: Coordinator;
  title: string;
  profiles: readonly RecipeOption[];
  onClose: () => void;
  onSave: (recipe: CoordinatorRecipe | null) => Promise<void>;
}) {
  const t = useTranslations('work.coordinators.list');
  const tCommon = useTranslations('common');
  const [provider, setProvider] = useState(coordinator.inherits ? '' : coordinator.recipe.provider);
  const [model, setModel] = useState(coordinator.inherits ? '' : coordinator.recipe.model ?? '');
  const [effort, setEffort] = useState(coordinator.inherits ? '' : coordinator.recipe.effort ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const chosen = profiles.find((p) => p.id === provider) ?? null;
  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await onSave(provider ? { provider, model: model || null, effort: effort || null } : null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog
      title={t('profileOf', { title })}
      description={t('profileDetail')}
      onClose={onClose}
      onSubmit={() => void save()}
      dismissible={!saving}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            {tCommon('cancel')}
          </Button>
          <Button onClick={() => void save()} disabled={saving}>
            {tCommon('save')}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={t('agentProfile')} htmlFor="coordinator-profile">
          <Select
            id="coordinator-profile"
            value={provider}
            onChange={(e) => {
              setProvider(e.target.value);
              setModel('');
              setEffort('');
            }}
          >
            <option value="">{t('kindDefault')}</option>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </Select>
        </Field>
        {chosen && chosen.models.length > 0 && (
          <Field label={t('model')} htmlFor="coordinator-model">
            <Select id="coordinator-model" value={model} onChange={(e) => setModel(e.target.value)}>
              <option value="">{t('agentDefault')}</option>
              {chosen.models.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {chosen && chosen.efforts.length > 0 && (
          <Field label={t('effort')} htmlFor="coordinator-effort">
            <Select id="coordinator-effort" value={effort} onChange={(e) => setEffort(e.target.value)}>
              <option value="">{t('agentDefault')}</option>
              {chosen.efforts.map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}
