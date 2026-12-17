'use client';

import { useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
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
import { useWorkspaceAdministration } from '@/hooks/use-workspace-administration';
import { canModifySkill, skillScopesFor } from '@/lib/skill-permissions';
import { SCOPE_LABELS } from '../skills-model';

const SCOPE_OPTIONS: Record<SkillScope, string> = {
  user: 'Private (only me)',
  workspace: 'Workspace',
  organization: 'Organization',
};

const FIELD_LABELS: Record<string, string> = {
  name: 'Name',
  slug: 'Slug',
  description: 'Description',
  prompt: 'Prompt',
  scope: 'Visibility',
  enabled: 'Enabled',
};

/**
 * A skill's page under Workspace settings › Skills: the header of an instance's page (its name, its
 * /slug and id), Save at its right, faded until something changes, the unsaved bar; the edits are
 * kept for a return to the page (`usePageDraft`).
 */
export default function SkillEditorPage() {
  const params = useParams();
  const workspaceId = params.workspaceId as string;
  const skillId = params.skillId as string;

  const { skillsByWorkspace, fetchSkills, updateSkill } = useSkillsStore();
  const currentUserId = useAuthStore((s) => s.user?.id);
  const editor = { userId: currentUserId, ...useWorkspaceAdministration(workspaceId) };

  const skill = useMemo(
    () => (skillsByWorkspace[workspaceId] ?? []).find((s) => s.id === skillId),
    [skillsByWorkspace, workspaceId, skillId]
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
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

  const canModify = skill ? canModifySkill(skill, editor) : false;
  // The scopes this person may give, and the one the skill has.
  const scopeOptions = skillScopesFor(editor, skill?.scope);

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
      setError(err instanceof Error ? err.message : 'Failed to save skill');
    } finally {
      setSaving(false);
    }
  };

  if (!skill || !values) {
    return <Loading label="Loading skill…" />;
  }

  return (
    <div className="space-y-6">
      <InstanceBack href={`/workspace/${workspaceId}/settings/skills`} label="skills" />
      <InstanceHeader
        name={skill.name}
        id={skill.id}
        slug={skill.slug}
        meta={<span>{SCOPE_LABELS[skill.scope]}</span>}
        actions={
          <FormSaveButton dirty={dirty} saving={saving} saved={saved} onSave={() => void handleSave()} disabled={!canModify} />
        }
      />

      {!canModify && (
        <Notice>
          {skill.scope === 'user'
            ? 'Only the creator can modify this private skill.'
            : skill.scope === 'organization'
              ? "Only the organization's admins can modify an organization skill. Run it in the chat with its command."
              : "Only the workspace's admins can modify a shared skill. Run it in the chat with its command."}
        </Notice>
      )}
      {error && <Notice tone="error">{error}</Notice>}
      <UnsavedBar
        show={dirty}
        conflicts={draft.conflicts.map((field) => FIELD_LABELS[field] ?? field)}
        onDiscard={draft.discard}
        disabled={saving}
      />

      <Card>
        <div className="grid gap-4">
          <div className="grid grid-cols-2 gap-4">
            <Field label="Name">
              <Input
                type="text"
                aria-label="Name"
                value={values.name}
                onChange={(e) => set({ name: e.target.value })}
                disabled={!canModify}
              />
            </Field>
            <Field label="Slug">
              <Input
                type="text"
                aria-label="Slug"
                value={values.slug}
                onChange={(e) => set({ slug: e.target.value })}
                disabled={!canModify}
                className="font-mono"
              />
            </Field>
          </div>
          <Field label="Description">
            <Input
              type="text"
              aria-label="Description"
              value={values.description}
              onChange={(e) => set({ description: e.target.value })}
              disabled={!canModify}
            />
          </Field>
          <Field label="Prompt">
            <Textarea
              aria-label="Prompt"
              value={values.prompt}
              onChange={(e) => set({ prompt: e.target.value })}
              disabled={!canModify}
              rows={12}
            />
          </Field>
          <div className="flex items-end gap-6">
            <Field label="Visibility">
              <Select
                aria-label="Visibility"
                value={values.scope}
                onChange={(e) => set({ scope: e.target.value })}
                disabled={!canModify}
                className="w-auto"
              >
                {scopeOptions.map((option) => (
                  <option key={option} value={option}>
                    {SCOPE_OPTIONS[option]}
                  </option>
                ))}
              </Select>
            </Field>
            <Checkbox
              checked={values.enabled}
              onCheckedChange={(checked) => set({ enabled: checked })}
              disabled={!canModify}
              label="Enabled"
              className="h-9"
            />
          </div>
        </div>
      </Card>
    </div>
  );
}
