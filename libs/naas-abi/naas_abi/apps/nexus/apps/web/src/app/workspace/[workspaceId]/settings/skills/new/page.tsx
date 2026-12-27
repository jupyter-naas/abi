'use client';

/**
 * Workspace settings › Skills › Create skill: a page, as Create workspace is, with the header of an
 * instance's page and Create at its right, faded until the skill has a name and a prompt. The form is
 * kept for a return to the page (`usePageDraft`); once created, the skill's page opens.
 */
import { useMemo, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { useSkillsStore, type SkillScope } from '@/stores/skills';
import { usePageDraft } from '@/hooks/use-page-state';
import { Input, Select, Textarea } from '@/components/ui/input';
import { InstanceHeader } from '@/components/access/instance-header';
import { FormSaveButton, InstanceBack, UnsavedBar } from '@/components/settings/instance-form';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { usePolicyHref } from '@/components/settings/use-policy-href';

const NEW_SKILL: { name: string; slug: string; description: string; prompt: string; scope: string } = {
  name: '',
  slug: '',
  description: '',
  prompt: '',
  scope: 'user',
};

export default function NewSkillPage() {
  // Links keep the policy picked (`?policy=`).
  const policyHref = usePolicyHref();
  const t = useTranslations('settings.workspace.skills');
  const tc = useTranslations('common');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  const workspaceId = useParams().workspaceId as string;
  const router = useRouter();
  const { createSkill } = useSkillsStore();
  const server = useMemo(() => ({ ...NEW_SKILL }), []);
  const draft = usePageDraft(workspaceId ? { scope: `workspace:${workspaceId}`, page: 'skills', detail: 'new' } : null, server);
  const values = draft.values ?? server;
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const list = `/workspace/${workspaceId}/settings/skills`;
  const ready = !!values.name.trim() && !!values.prompt.trim();

  const create = async () => {
    if (!ready) return;
    setCreating(true);
    setError(null);
    try {
      const skill = await createSkill(workspaceId, {
        name: values.name.trim(),
        slug: values.slug.trim() || undefined,
        description: values.description.trim() || undefined,
        prompt: values.prompt,
        scope: values.scope as SkillScope,
      });
      draft.discard();
      router.push(policyHref(`${list}/${skill.id}`));
    } catch (e) {
      setError(e instanceof Error ? e.message : msg('settings.workspace.skills.new.createFailed'));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-6">
      <InstanceBack href={list} label={pages.item('skills')} />
      <InstanceHeader
        name={values.name.trim() || t('new.untitled')}
        id={null}
        slug={values.slug.trim() || null}
        meta={<span>{t('new.meta')}</span>}
        actions={
          <FormSaveButton dirty={ready} saving={creating} onSave={() => void create()} label={t('create')} action="create" />
        }
      />
      {error && <Notice tone="error">{text(error)}</Notice>}
      <UnsavedBar show={draft.dirty.length > 0} onDiscard={draft.discard} disabled={creating} />

      <Card>
        <div className="grid gap-4">
          <div className="grid grid-cols-2 gap-4">
            <Field label={t('new.nameRequired')}>
              <Input
                type="text"
                aria-label={tc('name')}
                value={values.name}
                onChange={(e) => draft.set({ name: e.target.value })}
                placeholder={t('new.namePlaceholder')}
                autoFocus
              />
            </Field>
            <Field label={t('fields.slug')}>
              <Input
                type="text"
                aria-label={t('fields.slug')}
                value={values.slug}
                onChange={(e) => draft.set({ slug: e.target.value })}
                placeholder={t('new.slugPlaceholder')}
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
              onChange={(e) => draft.set({ description: e.target.value })}
              placeholder={t('new.descriptionPlaceholder')}
            />
          </Field>
          <Field label={t('new.promptRequired')}>
            <Textarea
              aria-label={t('fields.prompt')}
              value={values.prompt}
              onChange={(e) => draft.set({ prompt: e.target.value })}
              placeholder={t('new.promptPlaceholder')}
              rows={8}
            />
          </Field>
          <Field label={t('fields.visibility')}>
            <Select
              aria-label={t('fields.visibility')}
              value={values.scope}
              onChange={(e) => draft.set({ scope: e.target.value })}
              className="w-auto"
            >
              <option value="user">{t('scopeOptions.user')}</option>
              <option value="workspace">{tc('workspace')}</option>
              <option value="organization">{tc('organization')}</option>
            </Select>
          </Field>
        </div>
      </Card>
    </div>
  );
}
