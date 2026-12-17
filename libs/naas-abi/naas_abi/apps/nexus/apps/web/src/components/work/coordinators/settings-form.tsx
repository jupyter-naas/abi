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

const RECIPES: { name: keyof Pick<CoordinatorSettings, 'project_recipe' | 'workspace_recipe' | 'organisation_recipe' | 'master_recipe'>; label: string }[] = [
  { name: 'project_recipe', label: 'Project coordinators' },
  { name: 'workspace_recipe', label: 'Business workspace coordinators' },
  { name: 'organisation_recipe', label: 'Organisation coordinators' },
  { name: 'master_recipe', label: 'Masters' },
];

const NUMBERS: { name: SettingsNumber; label: string; hint: string }[] = [
  {
    name: 'wait_timeout_minutes',
    label: 'Wait timeout (minutes)',
    hint: 'A wait that a coordinator holds this long goes to its person.',
  },
  { name: 'idle_stop_minutes', label: 'Idle stop (minutes)', hint: 'A coordinator with nothing to do stops after this time.' },
  { name: 'quiet_minutes', label: 'Quiet time (minutes)', hint: 'A project with no agent at work this long wakes its coordinator. 0: never.' },
  { name: 'max_open_threads', label: 'Open threads', hint: 'The open threads of one coordinator, at most.' },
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
  if (!draft) return <Loading label="Loading the settings…" />;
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
      toast.success('Settings › Coordinators saved');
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
      aria-label="Settings › Coordinators"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
      data-testid="coordinator-settings"
    >
      <p className="work-coordinators-meta">
        These settings hold for the whole organisation. Each person switches their own coordinators on and chooses their profile.
      </p>
      {stale && (
        <Notice tone="warning">
          Someone saved these settings since you read them.{' '}
          <Button
            size="sm"
            variant="link"
            onClick={() => {
              setStale(false);
              setReads((n) => n + 1);
            }}
          >
            Read them again
          </Button>
        </Notice>
      )}
      <fieldset className="work-coordinators-fieldset">
        <legend>Default profiles</legend>
        {RECIPES.map(({ name, label }) => (
          <RecipeField key={name} id={`settings-${name}`} label={label} recipe={draft[name]} profiles={profiles} onChange={(r) => setRecipe(name, r)} />
        ))}
      </fieldset>
      <fieldset className="work-coordinators-fieldset">
        <legend>Limits</legend>
        {NUMBERS.map(({ name, label, hint }) => (
          <Field key={name} label={label} hint={hint} error={errors[name]} htmlFor={`settings-${name}`}>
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
        label="Home project"
        hint="Where the organisation's coordinators and the Masters run."
        error={errors.home_project}
        htmlFor="settings-home-project"
      >
        <Select
          id="settings-home-project"
          value={draft.home_project === null ? '' : String(draft.home_project)}
          onChange={(e) => setDraft((d) => (d ? { ...d, home_project: e.target.value ? Number(e.target.value) : null } : d))}
        >
          <option value="">None</option>
          {!homeKnown && <option value={String(draft.home_project)}>Project {draft.home_project}</option>}
          {projects.map((p) => (
            <option key={p.id} value={String(p.id)}>
              {p.name}
            </option>
          ))}
        </Select>
      </Field>
      <div>
        <Button type="submit" disabled={!valid || saving} data-testid="settings-save">
          Save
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
        <Field label="Model" htmlFor={`${id}-model`}>
          <Select id={`${id}-model`} value={recipe.model ?? ''} onChange={(e) => onChange({ ...recipe, model: e.target.value || null })}>
            <option value="">The agent’s default</option>
            {chosen.models.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {chosen && chosen.efforts.length > 0 && (
        <Field label="Effort" htmlFor={`${id}-effort`}>
          <Select id={`${id}-effort`} value={recipe.effort ?? ''} onChange={(e) => onChange({ ...recipe, effort: e.target.value || null })}>
            <option value="">The agent’s default</option>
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
