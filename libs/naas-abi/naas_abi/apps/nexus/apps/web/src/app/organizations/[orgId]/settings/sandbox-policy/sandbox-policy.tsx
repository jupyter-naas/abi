'use client';

/**
 * Organization › Access › Sandbox policy: the floor of the hosts that the agents'
 * sandboxes of every workspace of the organization may reach. Blocked hosts (no level
 * allows them), the boundary (when it is not empty, a workspace allows only hosts inside
 * it), hosts allowed in every sandbox, whether an agent may ask for another host, and
 * whether an agent may run directly as its user on the user's own enrolled machine (direct
 * mode: off by default; each change is in the activity log). Its owners and admins change it; the page is "not offered" when the organization does
 * not offer agent sessions (`GET` is a 404).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import { ShieldCheck } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox } from '@/components/ui/checkbox';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { AllowedListEditor, PatternListEditor } from '@/components/sandbox-policy/host-lists';
import { isApiError } from '@/lib/agent-sessions/api';
import {
  createSandboxPolicyApi,
  draftChanged,
  draftOf,
  saveErrorMessage,
  savedSummary,
  type PolicyDraft,
  type PolicyRead,
  type SandboxPolicyApi,
} from '@/lib/agent-sessions/sandbox-policy';
import { authFetch } from '@/stores/auth';
import '@/components/sandbox-policy/sandbox-policy.css';

type Status = 'loading' | 'ready' | 'not_offered' | 'forbidden' | 'error';

export function OrgSandboxPolicy({ orgId, api }: { orgId: string; api: SandboxPolicyApi }) {
  const t = useTranslations('settings.sandboxPolicy');
  const tCommon = useTranslations('common');
  const [status, setStatus] = useState<Status>('loading');
  const [read, setRead] = useState<PolicyRead | null>(null);
  const [draft, setDraft] = useState<PolicyDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const answer = await api.organization(orgId, signal);
        setRead(answer);
        setDraft(draftOf(answer.policy));
        setStatus('ready');
      } catch (err) {
        if (signal?.aborted) return;
        if (isApiError(err, 'not_found')) setStatus('not_offered');
        else if (isApiError(err, 'forbidden')) setStatus('forbidden');
        else setStatus('error');
      }
    },
    [api, orgId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const changed = useMemo(() => !!read && !!draft && draftChanged(draft, read.policy), [read, draft]);
  const editable = read?.rights.update === true;

  const save = async () => {
    if (!read || !draft) return;
    setSaving(true);
    setError(null);
    try {
      const saved = await api.saveOrganization(orgId, { ...draft, if_version: read.policy.version });
      setRead({ policy: saved.policy, rights: read.rights });
      setDraft(draftOf(saved.policy));
      toast({ tone: 'success', title: savedSummary(saved.sandboxes) });
    } catch (err) {
      setError(saveErrorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const edit = (change: Partial<PolicyDraft>) => setDraft((current) => (current ? { ...current, ...change } : current));

  const header = (
    <PageHeader
      title={t('title')}
      description={t('organization.description')}
      actions={
        editable ? (
          <>
            <Button variant="secondary" size="sm" disabled={!changed || saving} onClick={() => read && setDraft(draftOf(read.policy))}>
              {t('discard')}
            </Button>
            <Button size="sm" disabled={!changed || saving} onClick={() => void save()} data-testid="sandbox-policy-save">
              {saving && <Spinner size={12} />}
              {tCommon('save')}
            </Button>
          </>
        ) : undefined
      }
    />
  );

  if (status === 'loading') return <Loading label={t('loading')} />;
  if (status !== 'ready' || !read || !draft) {
    return (
      <div className="sandbox-policy-page">
        {header}
        {status === 'not_offered' ? (
          <EmptyState
            framed
            icon={<ShieldCheck size={24} aria-hidden="true" />}
            title={t('organization.notOffered')}
            description={t('organization.notOfferedHint')}
          />
        ) : (
          <Notice tone="error">
            {status === 'forbidden' ? t('organization.forbidden') : t('unreadable')}
          </Notice>
        )}
      </div>
    );
  }

  return (
    <div className="sandbox-policy-page" data-testid="org-sandbox-policy">
      {header}
      {!editable && <Notice>{t('organization.readOnly')}</Notice>}
      {error && <Notice tone="error">{error}</Notice>}

      <Card title={t('blocked')} description={t('organization.blockedHint')}>
        <PatternListEditor
          testId="sandbox-policy-blocked"
          entries={draft.blocked}
          onChange={(blocked) => edit({ blocked })}
          readOnly={!editable}
          emptyText={t('organization.blockedEmpty')}
          addLabel={t('blockHost')}
        />
      </Card>

      <Card
        title={t('boundary')}
        description={t('organization.boundaryHint')}
      >
        <PatternListEditor
          testId="sandbox-policy-boundary"
          entries={draft.may_allow}
          onChange={(may_allow) => edit({ may_allow })}
          readOnly={!editable}
          emptyText={t('organization.boundaryEmpty')}
          addLabel={t('organization.boundaryAdd')}
        />
      </Card>

      <Card title={t('allowed')} description={t('organization.allowedHint')}>
        <AllowedListEditor
          testId="sandbox-policy-allowed"
          entries={draft.allowed}
          onChange={(allowed) => edit({ allowed })}
          readOnly={!editable}
          emptyText={t('organization.allowedEmpty')}
        />
      </Card>

      <Card title={t('organization.accessRequests')}>
        <Checkbox
          checked={draft.access_requests}
          disabled={!editable}
          onCheckedChange={(access_requests) => edit({ access_requests })}
          label={t('organization.accessRequestsHint')}
          data-testid="sandbox-policy-access-requests"
        />
      </Card>

      <Card
        title={t('organization.machines')}
        description={t('organization.machinesHint')}
      >
        <Checkbox
          checked={draft.direct_on_machines}
          disabled={!editable}
          onCheckedChange={(direct_on_machines) => edit({ direct_on_machines })}
          label={t('organization.direct')}
          data-testid="sandbox-policy-direct-mode"
        />
        {draft.direct_on_machines && (
          <Notice tone="warning">
            {t('organization.directHint')}
          </Notice>
        )}
      </Card>
    </div>
  );
}

export default function OrgSandboxPolicyPage() {
  const orgId = useParams().orgId as string;
  const api = useMemo(() => createSandboxPolicyApi(authFetch), []);
  return <OrgSandboxPolicy key={orgId} orgId={orgId} api={api} />;
}
