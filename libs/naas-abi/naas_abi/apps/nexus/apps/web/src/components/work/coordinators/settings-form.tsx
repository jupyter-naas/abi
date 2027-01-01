'use client';

/**
 * Settings › Coordinators of the organisation, for its admins: the agent of each kind of coordinator and
 * of the Masters, one row each; the limits (the wait timeout before a wait goes up the person's chain, the
 * idle stop, the quiet time, the open threads of one coordinator); and the home project, where the
 * organisation's coordinators and the Masters run.
 *
 * Saved over the version read: when someone saved since, the page says so and reads them again. Leaving
 * with changes asks first.
 */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { LeaveGuard } from '@/components/shell/leave-guard';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Input, Select } from '@/components/ui/input';
import { LoadError, Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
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
  { name: 'master_recipe', label: msg('work.coordinators.master.kind') },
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
  const tMaster = useTranslations('work.coordinators.master');
  const [draft, setDraft] = useState<CoordinatorSettings | null>(null);
  /** As read or saved last. */
  const [stored, setStored] = useState<CoordinatorSettings | null>(null);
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
        setStored(found);
        setError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, reads]);

  const readAgain = () => {
    setStale(false);
    setReads((n) => n + 1);
  };
  if (error && !draft) return <LoadError onRetry={readAgain}>{error}</LoadError>;
  if (!draft) {
    return (
      <SkeletonGroup label={t('loading')}>
        {[0, 1, 2, 3].map((row) => (
          <Skeleton key={row} className="h-9 w-full" />
        ))}
      </SkeletonGroup>
    );
  }
  const dirty = JSON.stringify(draft) !== JSON.stringify(stored);
  const errors = settingsErrors(draft);
  const valid = Object.keys(errors).length === 0;

  const setRecipe = (name: (typeof RECIPES)[number]['name'], recipe: CoordinatorRecipe) =>
    setDraft((d) => (d ? { ...d, [name]: recipe } : d));
  const save = async () => {
    if (!valid || !dirty) return;
    setSaving(true);
    setStale(false);
    try {
      const saved = await api.saveSettings(workspaceId, draft);
      setDraft(saved);
      setStored(saved);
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
      {/* The settings are a tab: a link to the same path, with no `tab`, leaves them. */}
      <LeaveGuard on={dirty} pageParam="tab" />
      <p className="work-coordinators-note">{t('description')}</p>
      {error && <LoadError onRetry={readAgain}>{error}</LoadError>}
      {stale && (
        <Notice
          tone="warning"
          action={
            <Button size="sm" variant="secondary" onClick={readAgain}>
              {t('readAgain')}
            </Button>
          }
        >
          {t('stale')}
        </Notice>
      )}
      <section className="work-coordinators-section">
        <h3>{t('defaultProfiles')}</h3>
        <p className="work-coordinators-note">{t('defaultDetail')}</p>
        {RECIPES.map(({ name, label }) => (
          <RecipeRow key={name} id={`settings-${name}`} kind={translate(label)} recipe={draft[name]} profiles={profiles} onChange={(r) => setRecipe(name, r)} />
        ))}
      </section>
      <section className="work-coordinators-section">
        <h3>{t('limits')}</h3>
        <div className="work-coordinators-limits">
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
        </div>
      </section>
      <Field label={t('homeProject')} hint={tMaster('home')} error={errors.home_project} htmlFor="settings-home-project">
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
      <div className="work-coordinators-answers">
        <Button type="submit" disabled={!dirty || !valid || saving} data-testid="settings-save">
          {saving ? tCommon('saving') : tCommon('save')}
        </Button>
        <Button variant="ghost" onClick={() => setDraft(stored)} disabled={!dirty || saving} data-testid="settings-discard">
          {t('discard')}
        </Button>
      </div>
    </form>
  );
}

/** The agent of one kind: its profile, its model and its effort, side by side. */
function RecipeRow({
  id,
  kind,
  recipe,
  profiles,
  onChange,
}: {
  id: string;
  kind: string;
  recipe: CoordinatorRecipe;
  profiles: readonly RecipeOption[];
  onChange: (recipe: CoordinatorRecipe) => void;
}) {
  const t = useTranslations('work.coordinators.settings');
  const chosen = profiles.find((p) => p.id === recipe.provider) ?? null;
  const part = (name: 'model' | 'effort', label: string, offered: readonly string[]) => (
    <Select
      id={`${id}-${name}`}
      aria-label={label}
      value={recipe[name] ?? ''}
      disabled={offered.length === 0 && recipe[name] === null}
      onChange={(e) => onChange({ ...recipe, [name]: e.target.value || null })}
    >
      <option value="">{t('agentDefault')}</option>
      {[...new Set([...offered, ...(recipe[name] ? [recipe[name]] : [])])].map((value) => (
        <option key={value} value={value}>
          {value}
        </option>
      ))}
    </Select>
  );
  return (
    <div className="work-coordinators-recipe" role="group" aria-label={kind}>
      <span>{kind}</span>
      <Select
        id={id}
        aria-label={t('agentOf', { kind })}
        value={recipe.provider}
        onChange={(e) => onChange({ provider: e.target.value, model: null, effort: null })}
      >
        {!chosen && <option value={recipe.provider}>{recipe.provider}</option>}
        {profiles.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </Select>
      {part('model', t('modelOf', { kind }), chosen?.models ?? [])}
      {part('effort', t('effortOf', { kind }), chosen?.efforts ?? [])}
    </div>
  );
}
