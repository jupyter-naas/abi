'use client';

/**
 * Workspace settings › Agents › Create agent: a page, as Create workspace is, with the header of an
 * instance's page (its name as typed, no id yet) and Create at its right, faded until the agent is
 * named. The form is kept for a return to the page (`usePageDraft`); once created, the agent's page
 * opens.
 */
import { useMemo, useState } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { useWorkspaceSettingsText } from '@/components/shell/settings-nav';
import { cn } from '@/lib/utils';
import { useAgentsStore, type Agent } from '@/stores/agents';
import { usePageDraft } from '@/hooks/use-page-state';
import { Button } from '@/components/ui/button';
import { Input, Textarea } from '@/components/ui/input';
import { InstanceHeader } from '@/components/access/instance-header';
import { FormSaveButton, InstanceBack, UnsavedBar } from '@/components/settings/instance-form';
import { Field } from '@/components/ui/field';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { AGENT_ICONS, AGENT_ICON_OPTIONS } from '../agent-icons';
import { usePolicyHref } from '@/components/settings/use-policy-href';

const NEW_AGENT = {
  name: '',
  description: '',
  icon: 'sparkles' as Agent['icon'],
  systemPrompt: 'You are a helpful AI assistant.',
};

export default function NewAgentPage() {
  // Links keep the policy picked (`?policy=`).
  const policyHref = usePolicyHref();
  const t = useTranslations('settings.workspace.agents.new');
  const tf = useTranslations('settings.workspace.agents.detail.fields');
  const tc = useTranslations('common');
  const text = useText();
  const pages = useWorkspaceSettingsText();
  const workspaceId = useParams().workspaceId as string;
  const router = useRouter();
  const { addAgent } = useAgentsStore();
  const server = useMemo(() => ({ ...NEW_AGENT }), []);
  const draft = usePageDraft(workspaceId ? { scope: `workspace:${workspaceId}`, page: 'agents', detail: 'new' } : null, server);
  const values = draft.values ?? server;
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  const list = `/workspace/${workspaceId}/settings/agents`;

  const create = async () => {
    if (!values.name.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const id = await addAgent({
        name: values.name.trim(),
        description: values.description.trim(),
        icon: values.icon as Agent['icon'],
        systemPrompt: values.systemPrompt,
        providerId: null,
        provider: null,
        modelId: null,
        logoUrl: null,
        tools: ['search_knowledge', 'search_files', 'read_ontology'],
        capabilities: { memory: true, reasoning: false, vision: false },
        intentMappings: [],
      });
      draft.discard();
      router.push(policyHref(`${list}/${id}`));
    } catch (e) {
      setError(e instanceof Error ? e.message : msg('settings.workspace.agents.new.createFailed'));
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-6">
      <InstanceBack href={list} label={pages.item('agents')} />
      <InstanceHeader
        name={values.name.trim() || t('untitled')}
        id={null}
        meta={<span>{t('meta')}</span>}
        actions={
          <FormSaveButton
            dirty={!!values.name.trim()}
            saving={creating}
            onSave={() => void create()}
            label={t('create')}
            action="create"
          />
        }
      />
      {error && <Notice tone="error">{text(error)}</Notice>}
      <UnsavedBar show={draft.dirty.length > 0} onDiscard={draft.discard} disabled={creating} />

      <Card>
        <div className="grid gap-4">
          {/* On a phone, Name then Icon: side by side the icon row runs off the card. */}
          <div className="grid grid-cols-2 gap-4 max-md:grid-cols-1">
            <Field label={t('nameRequired')}>
              <Input
                type="text"
                aria-label={tc('name')}
                value={values.name}
                onChange={(e) => draft.set({ name: e.target.value })}
                placeholder={t('namePlaceholder')}
                autoFocus
              />
            </Field>
            <Field label={t('icon')}>
              <div className="flex flex-wrap gap-2">
                {AGENT_ICON_OPTIONS.map((icon) => {
                  const IconComp = AGENT_ICONS[icon];
                  return (
                    <Button
                      key={icon}
                      variant="secondary"
                      size="icon"
                      aria-label={icon}
                      onClick={() => draft.set({ icon })}
                      className={cn(
                        'h-9 w-9',
                        values.icon === icon && 'border-primary bg-primary/10 text-primary hover:bg-primary/10'
                      )}
                    >
                      <IconComp size={16} />
                    </Button>
                  );
                })}
              </div>
            </Field>
          </div>
          <Field label={tc('description')}>
            <Input
              type="text"
              aria-label={tc('description')}
              value={values.description}
              onChange={(e) => draft.set({ description: e.target.value })}
              placeholder={t('descriptionPlaceholder')}
            />
          </Field>
          <Field label={tf('systemPrompt')}>
            <Textarea
              aria-label={tf('systemPrompt')}
              value={values.systemPrompt}
              onChange={(e) => draft.set({ systemPrompt: e.target.value })}
              placeholder={t('promptPlaceholder')}
              rows={6}
              className="resize-y"
            />
          </Field>
        </div>
      </Card>
    </div>
  );
}
