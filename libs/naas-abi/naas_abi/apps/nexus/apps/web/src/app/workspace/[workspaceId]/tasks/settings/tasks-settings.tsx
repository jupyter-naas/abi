'use client';

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useFormatter, useTranslations } from 'next-intl';
import { ArrowDown, ArrowLeft, ArrowUp, Plus, Trash2, X } from 'lucide-react';
import { Header } from '@/components/shell/header';
import { Popover } from '@/components/database-view/primitives';
import { useText } from '@/i18n/message';
import { TASK_EVENT_GROUPS } from '@/lib/task-events';
import {
  MAX_FEED_LIMIT,
  MIN_FEED_LIMIT,
  TASK_ACTIVITY_FIELDS,
  TASK_PALETTE,
  DONE_STAGE,
  INBOX_STAGE,
  WEEKDAYS,
  weekdayName,
  tasksPath,
  tasksSettingsPath,
  type TaskChoice,
  type TaskColor,
  type TasksSettings,
} from '@/lib/tasks';
import { useTasksStore } from '@/stores/tasks';
import { TasksMenuBar } from '../components/tasks-menu-bar';
import '../tasks.css';

type Draft = Pick<
  TasksSettings,
  | 'iteration_weeks'
  | 'iteration_start_day'
  | 'stages'
  | 'priorities'
  | 'default_stage'
  | 'suggested_labels'
  | 'feed_enabled'
  | 'feed_events'
  | 'feed_limit'
>;

const toDraft = (settings: TasksSettings): Draft => ({
  iteration_weeks: settings.iteration_weeks,
  iteration_start_day: settings.iteration_start_day,
  stages: settings.stages.map((c) => ({ ...c })),
  priorities: settings.priorities.map((c) => ({ ...c })),
  default_stage: settings.default_stage,
  suggested_labels: [...settings.suggested_labels],
  feed_enabled: settings.feed_enabled,
  feed_events: [...settings.feed_events],
  feed_limit: settings.feed_limit,
});

function ColorPicker({
  value,
  disabled,
  onChange,
}: {
  value: TaskColor;
  disabled: boolean;
  onChange: (color: TaskColor) => void;
}) {
  const t = useTranslations('tasks.settings.colors');
  return (
    <Popover
      width="w-44"
      trigger={({ toggle }) => (
        <button
          type="button"
          className={`tasks-swatch tasks-dot-${value}`}
          title={t('current', { color: t(`names.${value}`) })}
          aria-label={t('current', { color: t(`names.${value}`) })}
          disabled={disabled}
          onClick={toggle}
        />
      )}
    >
      {(close) => (
        <div className="tasks-settings-swatches" role="radiogroup" aria-label={t('label')}>
          {TASK_PALETTE.map((color) => (
            <button
              key={color}
              type="button"
              role="radio"
              aria-checked={color === value}
              title={t(`names.${color}`)}
              aria-label={t(`names.${color}`)}
              className={`tasks-swatch tasks-dot-${color}`}
              onClick={() => {
                onChange(color);
                close();
              }}
            />
          ))}
        </div>
      )}
    </Popover>
  );
}

/**
 * Ordered stages or priorities. ``locked`` keys (Inbox, Done) cannot move or
 * go; ``fixedEnds`` keeps the first and last rows where they are.
 */
function ChoiceList({
  kind,
  choices,
  locked,
  fixedEnds,
  disabled,
  onChange,
}: {
  /** Which list: its title, hints and buttons come from `tasks.settings.<kind>`. */
  kind: 'stages' | 'priorities';
  choices: TaskChoice[];
  locked: string[];
  fixedEnds: boolean;
  disabled: boolean;
  onChange: (choices: TaskChoice[]) => void;
}) {
  const t = useTranslations(`tasks.settings.${kind}`);
  const tSettings = useTranslations('tasks.settings');
  const tCommon = useTranslations('common');
  const update = (index: number, patch: Partial<TaskChoice>) =>
    onChange(choices.map((c, i) => (i === index ? { ...c, ...patch } : c)));
  const move = (index: number, delta: number) => {
    const next = [...choices];
    [next[index], next[index + delta]] = [next[index + delta], next[index]];
    onChange(next);
  };
  const first = fixedEnds ? 1 : 0;
  const last = fixedEnds ? choices.length - 2 : choices.length - 1;
  const add = () => {
    // The new row's name is the person's to change: it is saved in their language.
    const fresh: TaskChoice = { key: '', label: t('newName'), color: 'slate' };
    // New stages go before Done; new priorities at the end.
    onChange(fixedEnds ? [...choices.slice(0, -1), fresh, choices[choices.length - 1]] : [...choices, fresh]);
  };

  return (
    <section className="tasks-settings-section">
      <div>
        <h2 className="tasks-settings-title">{t('title')}</h2>
        <p className="tasks-settings-hint">{t('description')}</p>
      </div>
      <ol className="tasks-settings-list">
        {choices.map((choice, index) => {
          const isLocked = locked.includes(choice.key);
          return (
            <li key={`${choice.key}-${index}`} className="tasks-settings-row">
              <ColorPicker value={choice.color} disabled={disabled} onChange={(color) => update(index, { color })} />
              <input
                className="tasks-drawer-input"
                value={choice.label}
                maxLength={40}
                disabled={disabled}
                aria-label={t('nameLabel')}
                onChange={(e) => update(index, { label: e.target.value })}
              />
              {isLocked && <span className="tasks-settings-badge">{tCommon('system')}</span>}
              <span className="tasks-settings-row-actions">
                <button
                  type="button"
                  className="tasks-icon-button"
                  title={tSettings('moveUp')}
                  disabled={disabled || isLocked || index <= first}
                  onClick={() => move(index, -1)}
                >
                  <ArrowUp size={13} />
                </button>
                <button
                  type="button"
                  className="tasks-icon-button"
                  title={tSettings('moveDown')}
                  disabled={disabled || isLocked || index >= last}
                  onClick={() => move(index, 1)}
                >
                  <ArrowDown size={13} />
                </button>
                <button
                  type="button"
                  className="tasks-icon-button"
                  title={isLocked ? tSettings('required', { name: choice.label }) : t('remove')}
                  disabled={disabled || isLocked || choices.length <= 1}
                  onClick={() => onChange(choices.filter((_, i) => i !== index))}
                >
                  <Trash2 size={13} />
                </button>
              </span>
            </li>
          );
        })}
      </ol>
      <button type="button" className="tasks-column-add tasks-column-add-inline" disabled={disabled} onClick={add}>
        <Plus size={12} /> {t('add')}
      </button>
    </section>
  );
}

function LabelEditor({
  labels,
  disabled,
  onChange,
}: {
  labels: string[];
  disabled: boolean;
  onChange: (labels: string[]) => void;
}) {
  const [draft, setDraft] = useState('');
  const t = useTranslations('tasks.settings.labels');
  const add = () => {
    const value = draft.split(/\s+/).join(' ').trim();
    setDraft('');
    if (value && !labels.includes(value)) onChange([...labels, value]);
  };
  return (
    <div className="tasks-drawer-chips">
      {labels.map((label) => (
        <span key={label} className="tasks-drawer-chip">
          {label}
          {!disabled && (
            <button
              type="button"
              className="tasks-drawer-chip-remove"
              title={t('remove', { label })}
              onClick={() => onChange(labels.filter((l) => l !== label))}
            >
              <X size={11} />
            </button>
          )}
        </span>
      ))}
      {!disabled && (
        <input
          className="tasks-drawer-chip-input"
          value={draft}
          maxLength={40}
          placeholder={t('placeholder')}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              add();
            }
          }}
          onBlur={add}
        />
      )}
    </div>
  );
}

export default function TasksSettingsPage() {
  const params = useParams();
  const workspaceId = params.workspaceId as string;
  const router = useRouter();
  const { load, loaded, settings, error, saveSettings, clearError } = useTasksStore();
  const [draft, setDraft] = useState<Draft>(() => toDraft(settings));
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const t = useTranslations('tasks.settings');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();

  useEffect(() => {
    if (workspaceId) void load(workspaceId, { force: true });
  }, [workspaceId, load]);
  // Start from the stored settings once loaded (and after each save).
  useEffect(() => setDraft(toDraft(settings)), [settings]);

  const disabled = !settings.can_edit || saving;
  const dirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(toDraft(settings)), [draft, settings]);
  const set = (patch: Partial<Draft>) => {
    setSaved(false);
    setDraft((d) => ({ ...d, ...patch }));
  };

  const save = async () => {
    setSaving(true);
    clearError();
    try {
      await saveSettings(draft);
      setSaved(true);
    } catch {
      // Shown in the error banner.
    } finally {
      setSaving(false);
    }
  };

  const triagedStages = draft.stages.filter((s) => s.key !== INBOX_STAGE);

  return (
    <div className="tasks-page">
      <Header
        title={t('title')}
        subtitle={t('subtitle')}
        nav={
          <TasksMenuBar
            onNewTask={() => router.push(tasksPath(workspaceId, { newTask: true }))}
            onSettings={() => router.push(tasksSettingsPath(workspaceId))}
          />
        }
      />
      {error && (
        <div className="tasks-error" role="alert">
          <span>{text(error)}</span>
          <button type="button" className="tasks-error-dismiss" title={tc('dismiss')} onClick={clearError}>
            <X size={12} />
          </button>
        </div>
      )}
      {loaded && !settings.can_edit && (
        <div className="tasks-notice" role="status">
          <span>{t('readOnly')}</span>
        </div>
      )}

      <div className="tasks-page-scroll">
        <div className="tasks-settings">
          <Link href={tasksPath(workspaceId)} className="tasks-settings-back">
            <ArrowLeft size={13} /> {t('back')}
          </Link>

          <section className="tasks-settings-section">
            <div>
              <h2 className="tasks-settings-title">{t('iterations.title')}</h2>
              <p className="tasks-settings-hint">{t('iterations.description')}</p>
            </div>
            <div className="tasks-drawer-fields">
              <label className="tasks-drawer-label" htmlFor="tasks-settings-weeks">{t('iterations.length')}</label>
              <select
                id="tasks-settings-weeks"
                className="tasks-drawer-select"
                value={draft.iteration_weeks}
                disabled={disabled}
                onChange={(e) => set({ iteration_weeks: Number(e.target.value) })}
              >
                {[1, 2, 3, 4].map((weeks) => (
                  <option key={weeks} value={weeks}>
                    {t('iterations.weeks', { count: weeks })}
                  </option>
                ))}
              </select>
              <label className="tasks-drawer-label" htmlFor="tasks-settings-start">{t('iterations.startsOn')}</label>
              <select
                id="tasks-settings-start"
                className="tasks-drawer-select"
                value={draft.iteration_start_day}
                disabled={disabled}
                onChange={(e) => set({ iteration_start_day: Number(e.target.value) })}
              >
                {WEEKDAYS.map((day) => (
                  <option key={day} value={day}>{weekdayName(format, day)}</option>
                ))}
              </select>
            </div>
          </section>

          <ChoiceList
            kind="stages"
            choices={draft.stages}
            locked={[INBOX_STAGE, DONE_STAGE]}
            fixedEnds
            disabled={disabled}
            onChange={(stages) =>
              set({
                stages,
                default_stage: stages.some((s) => s.key === draft.default_stage && s.key)
                  ? draft.default_stage
                  : stages[1]?.key || DONE_STAGE,
              })
            }
          />

          <section className="tasks-settings-section">
            <div>
              <h2 className="tasks-settings-title">{t('newTasks.title')}</h2>
              <p className="tasks-settings-hint">{t('newTasks.description')}</p>
            </div>
            <div className="tasks-drawer-fields">
              <label className="tasks-drawer-label" htmlFor="tasks-settings-default-stage">{t('newTasks.startsIn')}</label>
              <select
                id="tasks-settings-default-stage"
                className="tasks-drawer-select"
                value={draft.default_stage}
                disabled={disabled}
                onChange={(e) => set({ default_stage: e.target.value })}
              >
                {triagedStages
                  .filter((s) => s.key)
                  .map((stage) => (
                    <option key={stage.key} value={stage.key}>{stage.label}</option>
                  ))}
              </select>
            </div>
          </section>

          <ChoiceList
            kind="priorities"
            choices={draft.priorities}
            locked={[]}
            fixedEnds={false}
            disabled={disabled}
            onChange={(priorities) => set({ priorities })}
          />

          <section className="tasks-settings-section">
            <div>
              <h2 className="tasks-settings-title">{t('labels.title')}</h2>
              <p className="tasks-settings-hint">{t('labels.description')}</p>
            </div>
            <LabelEditor
              labels={draft.suggested_labels}
              disabled={disabled}
              onChange={(suggested_labels) => set({ suggested_labels })}
            />
          </section>

          <section className="tasks-settings-section">
            <div>
              <h2 className="tasks-settings-title">{t('feed.title')}</h2>
              <p className="tasks-settings-hint">{t('feed.description')}</p>
            </div>
            <div className="tasks-drawer-fields">
              <label className="tasks-drawer-label" htmlFor="tasks-settings-feed">{t('feed.show')}</label>
              <label className="tasks-settings-check">
                <input
                  id="tasks-settings-feed"
                  type="checkbox"
                  checked={draft.feed_enabled}
                  disabled={disabled}
                  onChange={(e) => set({ feed_enabled: e.target.checked })}
                />
                {draft.feed_enabled ? t('feed.on') : tc('off')}
              </label>
              <label className="tasks-drawer-label" htmlFor="tasks-settings-feed-limit">{t('feed.limit')}</label>
              <input
                id="tasks-settings-feed-limit"
                type="number"
                className="tasks-drawer-input tasks-settings-number"
                min={MIN_FEED_LIMIT}
                max={MAX_FEED_LIMIT}
                value={draft.feed_limit}
                disabled={disabled || !draft.feed_enabled}
                onChange={(e) => set({ feed_limit: Number(e.target.value) })}
              />
            </div>
            <div className="tasks-settings-event-groups">
              {TASK_EVENT_GROUPS.map((group) => (
                <fieldset key={group.id} className="tasks-settings-event-group" disabled={disabled || !draft.feed_enabled}>
                  <legend className="tasks-drawer-label">{t(`feed.groups.${group.id}`)}</legend>
                  {group.fields.map((field) => (
                    <label key={field} className="tasks-settings-check">
                      <input
                        type="checkbox"
                        checked={draft.feed_events.includes(field)}
                        onChange={(e) =>
                          set({
                            // Kept in the API's order, so an unchanged set compares equal.
                            feed_events: TASK_ACTIVITY_FIELDS.filter((f) =>
                              f === field ? e.target.checked : draft.feed_events.includes(f),
                            ),
                          })
                        }
                      />
                      {t(`feed.kinds.${field}`)}
                    </label>
                  ))}
                </fieldset>
              ))}
            </div>
          </section>

          {settings.can_edit && (
            <div className="tasks-settings-actions">
              {saved && !dirty && <span className="tasks-settings-hint">{tc('savedDot')}</span>}
              <button
                type="button"
                className="tasks-button"
                disabled={!dirty || saving}
                onClick={() => setDraft(toDraft(settings))}
              >
                {tc('discardChanges')}
              </button>
              <button
                type="button"
                className="tasks-button tasks-button-primary"
                disabled={!dirty || saving}
                onClick={() => void save()}
              >
                {saving ? tc('saving') : t('save')}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
