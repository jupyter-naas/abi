'use client';

import { useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { Checkbox } from '@/components/ui/checkbox';
import { Input, Select, Textarea } from '@/components/ui/input';
import { usePageDraft } from '@/hooks/use-page-state';
import { InstanceHeader } from '@/components/access/instance-header';
import { FormSaveButton, InstanceBack, UnsavedBar } from '@/components/settings/instance-form';
import { Field } from '@/components/ui/field';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { useSkillsStore, type SkillScope } from '@/stores/skills';
import { useAuthStore } from '@/stores/auth';

/** The fields of the form, by the key of their name in the catalog. */
type FieldId = 'name' | 'slug' | 'description' | 'prompt' | 'scope' | 'enabled';
const FIELD_IDS: readonly string[] = ['name', 'slug', 'description', 'prompt', 'scope', 'enabled'];

/**
 * A skill's page under Workspace settings › Skills: the header of an instance's page (its name, its
 * /slug and id), Save at its right, faded until something changes, the unsaved bar; the edits are
 * kept for a return to the page (`usePageDraft`).
 */
export default function SkillEditorPage() {
  const params = useParams();
  const workspaceId = params.workspaceId as string;
  const skillId = params.skillId as string;
  const t = useTranslations('settings.workspace.skills');
  const tc = useTranslations('common');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  const fieldLabel = (id: FieldId) =>
    id === 'name' || id === 'description' || id === 'enabled'
      ? tc(id)
      : t(`fields.${id === 'scope' ? 'visibility' : id}`);

  const { skillsByWorkspace, fetchSkills, updateSkill } = useSkillsStore();
  const currentUserId = useAuthStore((s) => s.user?.id);

  const skill = useMemo(
    () => (skillsByWorkspace[workspaceId] ?? []).find((s) => s.id === skillId),
    [skillsByWorkspace, workspaceId, skillId]
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (workspaceId) void fetchSkills(workspaceId, true);
  }, [workspaceId, fetchSkills]);

  // The skill as the store holds it, and the edits over it.
  const server = useMemo(
    () =>
      skill
        ? {
            name: skill.name,
            slug: skill.slug,
            description: skill.description ?? '',
            prompt: skill.prompt,
            scope: skill.scope as string,
            enabled: skill.enabled,
          }
        : null,
    [skill]
  );
  const draft = usePageDraft(
    workspaceId && skillId ? { scope: `workspace:${workspaceId}`, page: 'skills', detail: skillId } : null,
    server
  );
  const values = draft.values ?? server;
  const dirty =
    !!server && !!values && (Object.keys(server) as (keyof typeof server)[]).some((key) => server[key] !== values[key]);
  const set = (changes: Partial<NonNullable<typeof server>>) => {
    setSaved(false);
    draft.set(changes);
  };

  const canModify = skill ? skill.scope !== 'user' || skill.userId === currentUserId : false;

  const handleSave = async () => {
    if (!skill || !values) return;
    setSaving(true);
    setError(null);
    setSaved(false);
    try {
      await updateSkill(skill.id, {
        name: values.name.trim(),
        slug: values.slug.trim(),
        description: values.description.trim(),
        prompt: values.prompt,
        scope: values.scope as SkillScope,
        enabled: values.enabled,
      });
      draft.discard();
      setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (err) {
      setError(err instanceof Error ? err.message : msg('settings.workspace.skills.detail.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  if (!skill || !values) {
    return <Loading label={t('detail.loading')} />;
  }

  return (
    <div className="space-y-6">
      <InstanceBack href={`/workspace/${workspaceId}/settings/skills`} label={pages.item('skills')} />
      <InstanceHeader
        name={skill.name}
        id={skill.id}
        slug={skill.slug}
        meta={<span>{t(`scopes.${skill.scope}`)}</span>}
        actions={
          <FormSaveButton dirty={dirty} saving={saving} saved={saved} onSave={() => void handleSave()} disabled={!canModify} />
        }
      />

      {!canModify && <Notice>{t('detail.creatorOnly')}</Notice>}
      {error && <Notice tone="error">{text(error)}</Notice>}
      <UnsavedBar
        show={dirty}
        conflicts={draft.conflicts.map((field) => (FIELD_IDS.includes(field) ? fieldLabel(field as FieldId) : field))}
        onDiscard={draft.discard}
        disabled={saving}
      />

      <Card>
        <div className="grid gap-4">
          <div className="grid grid-cols-2 gap-4">
            <Field label={tc('name')}>
              <Input
                type="text"
                aria-label={tc('name')}
                value={values.name}
                onChange={(e) => set({ name: e.target.value })}
                disabled={!canModify}
              />
            </Field>
            <Field label={t('fields.slug')}>
              <Input
                type="text"
                aria-label={t('fields.slug')}
                value={values.slug}
                onChange={(e) => set({ slug: e.target.value })}
                disabled={!canModify}
                dir="ltr"
                className="font-mono"
              />
            </Field>
          </div>
          <Field label={tc('description')}>
            <Input
              type="text"
              aria-label={tc('description')}
              value={values.description}
              onChange={(e) => set({ description: e.target.value })}
              disabled={!canModify}
            />
          </Field>
          <Field label={t('fields.prompt')}>
            <Textarea
              aria-label={t('fields.prompt')}
              value={values.prompt}
              onChange={(e) => set({ prompt: e.target.value })}
              disabled={!canModify}
              rows={12}
            />
          </Field>
          <div className="flex items-end gap-6">
            <Field label={t('fields.visibility')}>
              <Select
                aria-label={t('fields.visibility')}
                value={values.scope}
                onChange={(e) => set({ scope: e.target.value })}
                disabled={!canModify}
                className="w-auto"
              >
                <option value="user">{t('scopeOptions.user')}</option>
                <option value="workspace">{tc('workspace')}</option>
                <option value="organization">{tc('organization')}</option>
              </Select>
            </Field>
            <Checkbox
              checked={values.enabled}
              onCheckedChange={(checked) => set({ enabled: checked })}
              disabled={!canModify}
              label={tc('enabled')}
              className="h-9"
            />
          </div>
        </div>
      </Card>
    </div>
  );
}
