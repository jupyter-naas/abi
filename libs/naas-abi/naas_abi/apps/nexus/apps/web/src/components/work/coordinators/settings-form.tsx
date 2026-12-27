'use client';

/**
 * Settings › Coordinators of the organisation, for its admins: the default profile of each
 * kind of coordinator and of the Masters, the limits (the wait timeout before a wait goes up
 * the person's chain, the idle stop, the quiet time, the open threads of one coordinator), and
 * the home project, where the organisation's coordinators and the Masters run.
 *
 * Saved over the version read: when someone saved since, the page says so and reads them again.
 */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { errorMessage, isWorkError } from '@/lib/work/api';
import {
  SETTINGS_BOUNDS,
  settingsErrors,
  type CoordinatorRecipe,
  type CoordinatorSettings,
  type CoordinatorsApi,
  type SettingsNumber,
} from '@/lib/work/coordinators';
import type { Project, RecipeOption } from '@/lib/work/types';

const RECIPES: { name: keyof Pick<CoordinatorSettings, 'project_recipe' | 'workspace_recipe' | 'organisation_recipe' | 'master_recipe'>; label: Message }[] = [
  { name: 'project_recipe', label: msg('work.coordinators.settings.recipes.project') },
  { name: 'workspace_recipe', label: msg('work.coordinators.settings.recipes.workspace') },
  { name: 'organisation_recipe', label: msg('work.coordinators.settings.recipes.organisation') },
  { name: 'master_recipe', label: msg('work.coordinators.settings.recipes.master') },
];

const NUMBERS: { name: SettingsNumber; label: Message; hint: Message }[] = [
  {
    name: 'wait_timeout_minutes',
    label: msg('work.coordinators.settings.numbers.wait.label'),
    hint: msg('work.coordinators.settings.numbers.wait.hint'),
  },
  { name: 'idle_stop_minutes', label: msg('work.coordinators.settings.numbers.idle.label'), hint: msg('work.coordinators.settings.numbers.idle.hint') },
  { name: 'quiet_minutes', label: msg('work.coordinators.settings.numbers.quiet.label'), hint: msg('work.coordinators.settings.numbers.quiet.hint') },
  { name: 'max_open_threads', label: msg('work.coordinators.settings.numbers.threads.label'), hint: msg('work.coordinators.settings.numbers.threads.hint') },
];

export function CoordinatorSettingsForm({
  workspaceId,
  api,
  profiles,
  projects,
}: {
  workspaceId: string;
  api: CoordinatorsApi;
  profiles: readonly RecipeOption[];
  projects: readonly Project[];
}) {
  const t = useTranslations('work.coordinators.settings');
  const tCommon = useTranslations('common');
  const [draft, setDraft] = useState<CoordinatorSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reads, setReads] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.settings(workspaceId, controller.signal).then(
      (found) => {
        if (controller.signal.aborted) return;
        setDraft(found);
        setError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, reads]);

  if (error && !draft) return <Notice tone="error">{error}</Notice>;
  if (!draft) return <Loading label={t('loading')} />;
  const errors = settingsErrors(draft);
  const valid = Object.keys(errors).length === 0;

  const setRecipe = (name: (typeof RECIPES)[number]['name'], recipe: CoordinatorRecipe) =>
    setDraft((d) => (d ? { ...d, [name]: recipe } : d));
  const save = async () => {
    if (!valid) return;
    setSaving(true);
    setStale(false);
    try {
      setDraft(await api.saveSettings(workspaceId, draft));
      toast.success(t('saved'));
    } catch (err) {
      if (isWorkError(err, 'conflict')) setStale(true);
      else toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };
  const homeKnown = draft.home_project === null || projects.some((p) => p.id === draft.home_project);

  return (
    <form
      className="work-coordinators-settings"
      aria-label={t('title')}
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      data-testid="coordinator-settings"
    >
      <p className="work-coordinators-meta">
        {t('description')}
      </p>
      {stale && (
        <Notice tone="warning">
          {t('stale')}{' '}
          <Button
            size="sm"
            variant="link"
            onClick={() => {
              setStale(false);
              setReads((n) => n + 1);
            }}
          >
            {t('readAgain')}
          </Button>
        </Notice>
      )}
      <fieldset className="work-coordinators-fieldset">
        <legend>{t('defaultProfiles')}</legend>
        {RECIPES.map(({ name, label }) => (
          <RecipeField key={name} id={`settings-${name}`} label={translate(label)} recipe={draft[name]} profiles={profiles} onChange={(r) => setRecipe(name, r)} />
        ))}
      </fieldset>
      <fieldset className="work-coordinators-fieldset">
        <legend>{t('limits')}</legend>
        {NUMBERS.map(({ name, label, hint }) => (
          <Field key={name} label={translate(label)} hint={translate(hint)} error={errors[name]} htmlFor={`settings-${name}`}>
            <Input
              id={`settings-${name}`}
              type="number"
              min={SETTINGS_BOUNDS[name].min}
              max={SETTINGS_BOUNDS[name].max}
              value={Number.isFinite(draft[name]) ? String(draft[name]) : ''}
              onChange={(e) => setDraft((d) => (d ? { ...d, [name]: e.target.value === '' ? NaN : Number(e.target.value) } : d))}
            />
          </Field>
        ))}
      </fieldset>
      <Field
        label={t('homeProject')}
        hint={t('homeProjectHint')}
        error={errors.home_project}
        htmlFor="settings-home-project"
      >
        <Select
          id="settings-home-project"
          value={draft.home_project === null ? '' : String(draft.home_project)}
          onChange={(e) => setDraft((d) => (d ? { ...d, home_project: e.target.value ? Number(e.target.value) : null } : d))}
        >
          <option value="">{tCommon('none')}</option>
          {!homeKnown && <option value={String(draft.home_project)}>{t('project', { id: String(draft.home_project) })}</option>}
          {projects.map((p) => (
            <option key={p.id} value={String(p.id)}>
              {p.name}
            </option>
          ))}
        </Select>
      </Field>
      <div>
        <Button type="submit" disabled={!valid || saving} data-testid="settings-save">
          {tCommon('save')}
        </Button>
      </div>
    </form>
  );
}

function RecipeField({
  id,
  label,
  recipe,
  profiles,
  onChange,
}: {
  id: string;
  label: string;
  recipe: CoordinatorRecipe;
  profiles: readonly RecipeOption[];
  onChange: (recipe: CoordinatorRecipe) => void;
}) {
  const t = useTranslations('work.coordinators.settings');
  const chosen = profiles.find((p) => p.id === recipe.provider) ?? null;
  return (
    <div className="work-coordinators-recipe">
      <Field label={label} htmlFor={id}>
        <Select id={id} value={recipe.provider} onChange={(e) => onChange({ provider: e.target.value, model: null, effort: null })}>
          {!chosen && <option value={recipe.provider}>{recipe.provider}</option>}
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </Field>
      {chosen && chosen.models.length > 0 && (
        <Field label={t('model')} htmlFor={`${id}-model`}>
          <Select id={`${id}-model`} value={recipe.model ?? ''} onChange={(e) => onChange({ ...recipe, model: e.target.value || null })}>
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
        <Field label={t('effort')} htmlFor={`${id}-effort`}>
          <Select id={`${id}-effort`} value={recipe.effort ?? ''} onChange={(e) => onChange({ ...recipe, effort: e.target.value || null })}>
            <option value="">{t('agentDefault')}</option>
            {chosen.efforts.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
        </Field>
      )}
    </div>
  );
}
