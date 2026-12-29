'use client';

/**
 * "My coordinators": the signed-in person's coordinator of the organisation, of this
 * Business workspace and of each of its projects. Each row says its state (off, live,
 * starting, asleep, refused with the reason), what its agent works with, and what waits in its chat; it
 * switches on (after the person's consent), off, and opens its chat.
 *
 * A switch-on is the person's consent that the coordinator acts for them, with its own
 * account, on their own tasks alone. A switch-off takes the consent back and stops it.
 */
import { useState } from 'react';
import { Bot, MessageSquare, Power, PowerOff, SlidersHorizontal } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import { useReadSessions } from '@/components/agent-session/use-read-sessions';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { errorMessage } from '@/lib/work/api';
import {
  coordinatorState,
  coordinatorTitle,
  kindLabel,
  type Coordinator,
  type CoordinatorRecipe,
  type CoordinatorsApi,
  type CoordinatorStateView,
} from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';
import { AgentRecipe } from './agent-recipe';

export const CONSENT_TEXT =
  msg('work.coordinators.list.consent');

const STATE_BADGE: Record<CoordinatorStateView['state'], 'success' | 'info' | 'neutral' | 'destructive' | 'outline'> = {
  live: 'success',
  starting: 'info',
  asleep: 'neutral',
  refused: 'destructive',
  off: 'outline',
};

export function StateBadge({ view }: { view: CoordinatorStateView }) {
  return (
    <Badge variant={STATE_BADGE[view.state]} data-state={view.state}>
      {view.label}
    </Badge>
  );
}

export function CoordinatorList({
  workspaceId,
  api,
  sessionsApi,
  coordinators,
  profiles,
  providers,
  projectNames,
  openKey,
  onOpen,
  onChanged,
}: {
  workspaceId: string;
  api: CoordinatorsApi;
  /** Reads each coordinator's session, for what its agent works with. */
  sessionsApi: AgentSessionsApi;
  coordinators: readonly Coordinator[];
  profiles: readonly RecipeOption[];
  /** The profile each agent provider names (`workflow-options`). */
  providers?: Readonly<Record<string, string>>;
  projectNames: ReadonlyMap<number, string>;
  openKey: string | null;
  onOpen: (key: string) => void;
  onChanged: (coordinator: Coordinator) => void;
}) {
  const t = useTranslations('work.coordinators.list');
  const tCommon = useTranslations('common');
  const [consent, setConsent] = useState<Coordinator | null>(null);
  const [profile, setProfile] = useState<Coordinator | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const idsOf = (list: readonly Coordinator[]) => list.flatMap((c) => (c.session_id ? [c.session_id] : []));
  const read = useReadSessions(sessionsApi, idsOf(coordinators), idsOf(coordinators.filter((c) => c.live)));

  const configure = async (coordinator: Coordinator, enabled: boolean) => {
    setBusy(coordinator.key);
    try {
      // The recipe it has stays: an inherited one stays the default of its kind.
      const recipe = coordinator.inherits ? null : coordinator.recipe;
      onChanged(await api.configure(workspaceId, coordinator.key, enabled, recipe));
      toast.success(enabled ? t('switchedOn') : t('switchedOff'), coordinatorTitle(coordinator, projectNames));
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(null);
      setConsent(null);
    }
  };

  return (
    <>
      <ul className="work-coordinators-list" aria-label={t('title')} data-testid="my-coordinators">
        {coordinators.map((coordinator) => {
          const view = coordinatorState(coordinator);
          const title = coordinatorTitle(coordinator, projectNames);
          const waiting = coordinator.unread + coordinator.requests + coordinator.escalations;
          return (
            <li
              key={coordinator.key}
              className="work-coordinators-row"
              data-open={coordinator.key === openKey || undefined}
              data-testid={`coordinator-${coordinator.key}`}
            >
              <div className="work-coordinators-row-main">
                <Bot size={16} aria-hidden="true" className="work-coordinators-icon" />
                <div className="min-w-0">
                  <span className="work-coordinators-title">{title}</span>
                  <span className="work-coordinators-meta">
                    {kindLabel(coordinator.kind)} ·{' '}
                    <AgentRecipe
                      sessionId={coordinator.session_id}
                      sessions={read}
                      recipe={coordinator.recipe}
                      inherits={coordinator.inherits}
                      profiles={profiles}
                      providers={providers}
                    />
                  </span>
                  {view.reason && (
                    <span className="work-coordinators-reason" role="note">
                      {view.reason}
                    </span>
                  )}
                </div>
                <StateBadge view={view} />
                {waiting > 0 && (
                  <Badge variant="primary" aria-label={t('unread', { unread: coordinator.unread, requests: coordinator.requests })}>
                    {waiting}
                  </Badge>
                )}
              </div>
              <div className="work-coordinators-row-actions">
                <Button
                  size="sm"
                  variant={coordinator.key === openKey ? 'primary' : 'secondary'}
                  onClick={() => onOpen(coordinator.key)}
                  aria-label={t('openChat', { title })}
                >
                  <MessageSquare size={14} aria-hidden="true" />
                  {t('chat')}
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setProfile(coordinator)}
                  aria-label={t('profileOf', { title })}
                >
                  <SlidersHorizontal size={14} aria-hidden="true" />
                  {tCommon('profile')}
                </Button>
                {coordinator.enabled ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy === coordinator.key}
                    onClick={() => void configure(coordinator, false)}
                    data-testid="coordinator-switch-off"
                  >
                    <PowerOff size={14} aria-hidden="true" />
                    {t('switchOff')}
                  </Button>
                ) : (
                  <Button
                    size="sm"
                    disabled={busy === coordinator.key}
                    onClick={() => setConsent(coordinator)}
                    data-testid="coordinator-switch-on"
                  >
                    <Power size={14} aria-hidden="true" />
                    {t('switchOn')}
                  </Button>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      <ConfirmDialog
        open={consent !== null}
        title={consent ? t('switchOnTitle', { title: coordinatorTitle(consent, projectNames) }) : t('switchOn')}
        description={translate(CONSENT_TEXT)}
        confirmLabel={t('switchOn')}
        destructive={false}
        busy={busy !== null}
        onConfirm={() => consent && void configure(consent, true)}
        onCancel={() => setConsent(null)}
      />
      {profile && (
        <ProfileDialog
          coordinator={profile}
          title={coordinatorTitle(profile, projectNames)}
          profiles={profiles}
          onClose={() => setProfile(null)}
          onSave={async (recipe) => {
            onChanged(await api.configure(workspaceId, profile.key, profile.enabled, recipe));
            toast.success(t('profileSaved'), coordinatorTitle(profile, projectNames));
            setProfile(null);
          }}
        />
      )}
    </>
  );
}

/** Its profile: the default of its kind (Settings › Coordinators), or an agent profile, model and effort. */
function ProfileDialog({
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
