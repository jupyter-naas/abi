'use client';

import { useCallback, useEffect, useState } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { dateTime } from '@/i18n/format';
import { IamAdminError } from '@/lib/iam-admin/api';
import { Ltr } from '@/components/ui/ltr';
import { useConfirm } from '@/components/ui/dialogs';
import type { DeclaredCatalog, ManifestStatus, ManifestView, PolicyDocument } from '@/lib/iam-admin/types';
import type { AccessViewProps, PlatformViewProps } from '../access-props';
import {
  initialChoice,
  isUnchanged,
  narrowed,
  problem,
  summarize,
  summaryText,
  toggleAction,
  toggleResource,
  type Choice,
} from './narrow-model';
import { useSharedPendingApprovals } from './pending-approvals';
import './approvals.css';

const message = (e: unknown) => (e instanceof IamAdminError ? e.message : String(e));
const STATUSES: (ManifestStatus | 'all')[] = ['pending', 'approved', 'rejected', 'superseded', 'all'];

/** What modules ask for, and the admin's answer: approve, narrow or reject. */
export function ApprovalsView({ api, can, nonce }: PlatformViewProps) {
  const t = useTranslations('access.approvals');
  const tc = useTranslations('common');
  const [status, setStatus] = useState<ManifestStatus | 'all'>('pending');
  const [items, setItems] = useState<ManifestView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The settings nav's badge: counted again after a decision or a refresh, not a minute later.
  const { reload: reloadPending } = useSharedPendingApprovals();

  const load = useCallback(async () => {
    try {
      setItems((await api.listManifests(status === 'all' ? undefined : status)).items);
      setError(null);
    } catch (e) {
      setError(message(e));
    }
  }, [api, status]);

  useEffect(() => {
    void load();
  }, [load, nonce]);

  const decided = useCallback(async () => {
    reloadPending();
    await load();
  }, [load, reloadPending]);

  useEffect(() => {
    if (nonce) reloadPending();
  }, [nonce, reloadPending]);

  return (
    <div className="access-approval">
      <div className="access-approval-filter">
        <label className="access-checkbox">
          {tc('status')}
          <select className="access-input" aria-label={tc('status')} value={status} onChange={(e) => setStatus(e.target.value as ManifestStatus | 'all')}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>{t('statusName', { status: s })}</option>
            ))}
          </select>
        </label>
      </div>
      {error && <p className="access-source-note" role="alert">{error}</p>}
      {items === null && !error && <p className="access-empty">{tc('loading')}</p>}
      {items?.length === 0 && <p className="access-empty">{t('empty', { status })}</p>}
      {items?.map((manifest) => (
        <ManifestCard key={`${manifest.principal_id}/${manifest.sha256}`} api={api} can={can} manifest={manifest} onDecided={decided} />
      ))}
    </div>
  );
}

function ManifestCard({
  api,
  can,
  manifest,
  onDecided,
}: Pick<AccessViewProps, 'api' | 'can'> & { manifest: ManifestView; onDecided: () => Promise<void> }) {
  const t = useTranslations('access.approvals');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const when = (value: string | null) => dateTime(format, value) || '–';
  const [mode, setMode] = useState<'view' | 'narrow' | 'reject'>('view');
  const [choice, setChoice] = useState<Choice>(() => initialChoice(manifest.document));
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // An approval gives the module what it asks for, at once: asked first (UX-01).
  const { confirm, dialog: confirmDialog } = useConfirm();

  const decide = async (call: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await call();
      setError(null);
      setMode('view');
      await onDecided();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  const pending = manifest.status === 'pending';
  const summary = summarize(manifest.document, choice);
  const blocked = problem(manifest.document, choice);
  const label = manifest.account_name ?? manifest.principal_id;

  return (
    <article className="access-approval-card" data-manifest={manifest.sha256}>
      {confirmDialog}
      <header className="access-approval-header">
        <div>
          <strong>{label}</strong>{' '}
          <span className="access-approval-status" data-status={manifest.status}>{t('statusName', { status: manifest.status })}</span>
        </div>
        <div className="access-approval-meta">
          <Ltr>{manifest.project}/{manifest.module_id}</Ltr> · <span className="access-mono">{manifest.sha256.slice(0, 12)}</span> · {t('submitted', { when: when(manifest.submitted_at) })}
          {manifest.decided_at && ` · ${t('decided', { when: when(manifest.decided_at) })}`}
          {manifest.reason && ` · ${manifest.reason}`}
        </div>
      </header>
      {error && <p className="access-source-note" role="alert">{error}</p>}
      <Statements document={manifest.document} choice={mode === 'narrow' ? choice : null} onAction={(i, a) => setChoice(toggleAction(choice, i, a))} onResource={(i, r) => setChoice(toggleResource(choice, i, r))} />
      {manifest.catalog && <DeclaredActions catalog={manifest.catalog} />}
      {pending && mode === 'view' && (
        <div className="access-approval-actions">
          {can('iam:ApproveManifest') && (
            <>
              <button type="button" className="access-button access-button-primary" disabled={busy} onClick={() =>
                  void (async () => {
                    const ok = await confirm({
                      title: t('confirm.title', { name: label }),
                      description: t('confirm.description', { count: manifest.document.statements.length }),
                      confirmLabel: t('approve'),
                      destructive: false,
                    });
                    if (ok) await decide(() => api.approveManifest(manifest.principal_id, manifest.sha256));
                  })()
                }>
                {t('approve')}
              </button>
              <button type="button" className="access-button" disabled={busy} onClick={() => setMode('narrow')}>
                {t('narrow')}
              </button>
            </>
          )}
          {can('iam:RejectManifest') && (
            <button type="button" className="access-button" disabled={busy} onClick={() => setMode('reject')}>
              {t('reject')}
            </button>
          )}
        </div>
      )}
      {pending && mode === 'narrow' && (
        <div className="access-approval-actions">
          <span className="access-approval-summary" role="status">{text(summaryText(summary))}</span>
          {blocked && <span className="access-approval-problem" role="alert">{text(blocked)}</span>}
          <button type="button" className="access-button" onClick={() => { setChoice(initialChoice(manifest.document)); setMode('view'); }}>
            {tc('cancel')}
          </button>
          <button
            type="button"
            className="access-button access-button-primary"
            disabled={busy || blocked !== null}
            onClick={() =>
              void decide(() =>
                isUnchanged(manifest.document, choice)
                  ? api.approveManifest(manifest.principal_id, manifest.sha256)
                  : api.approveManifest(manifest.principal_id, manifest.sha256, {
                      document: narrowed(manifest.document, choice),
                    }),
              )
            }
          >
            {isUnchanged(manifest.document, choice) ? t('approveAsSubmitted') : t('approveNarrowed')}
          </button>
        </div>
      )}
      {pending && mode === 'reject' && (
        <form
          className="access-approval-actions"
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim()) void decide(() => api.rejectManifest(manifest.principal_id, manifest.sha256, { reason: reason.trim() }));
          }}
        >
          <input className="access-input access-input-grow" aria-label={t('reason')} placeholder={t('reasonPlaceholder')} value={reason} onChange={(e) => setReason(e.target.value)} />
          <button type="button" className="access-button" onClick={() => setMode('view')}>{tc('cancel')}</button>
          <button type="submit" className="access-button access-button-primary" disabled={busy || !reason.trim()}>
            {t('rejectManifest')}
          </button>
        </form>
      )}
    </article>
  );
}

function Statements({
  document,
  choice,
  onAction,
  onResource,
}: {
  document: PolicyDocument;
  choice: Choice | null;
  onAction: (index: number, action: string) => void;
  onResource: (index: number, resource: string) => void;
}) {
  const t = useTranslations('access.approvals');
  const tCommon = useTranslations('common');
  return (
    <ol className="access-approval-statements">
      {document.statements.map((statement, index) => {
        const editable = choice !== null && statement.effect === 'Allow';
        return (
          <li key={index} className={`access-approval-statement access-approval-${statement.effect.toLowerCase()}`} data-effect={statement.effect}>
            <div className="access-approval-effect">
              {statement.effect}
              {statement.sid ? ` · ${statement.sid}` : ''}
              {choice !== null && statement.effect === 'Deny' && ` ${t('staysAsSubmitted')}`}
            </div>
            <div className="access-approval-columns">
              <ItemList
                title={tCommon('actions')}
                values={statement.actions}
                kept={editable ? choice[index].actions : null}
                onToggle={(v) => onAction(index, v)}
              />
              <ItemList
                title={t('resources')}
                values={statement.resources}
                kept={editable ? choice[index].resources : null}
                onToggle={(v) => onResource(index, v)}
              />
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function ItemList({
  title,
  values,
  kept,
  onToggle,
}: {
  title: string;
  values: string[];
  kept: Set<string> | null;
  onToggle: (value: string) => void;
}) {
  return (
    <div>
      <div className="access-approval-list-title">{title}</div>
      <ul className="access-approval-list">
        {values.map((value) => (
          <li key={value} className="access-mono">
            {kept ? (
              <label className="access-checkbox">
                <input type="checkbox" aria-label={value} checked={kept.has(value)} onChange={() => onToggle(value)} />
                <Ltr>{value}</Ltr>
              </label>
            ) : (
              <Ltr>{value}</Ltr>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The actions a module declares under its own service: registered when the manifest is
 *  approved, as submitted (narrowing applies to the permissions above, not to these). */
function DeclaredActions({ catalog }: { catalog: DeclaredCatalog }) {
  const t = useTranslations('access.approvals.declared');
  return (
    <section className="access-approval-catalog" aria-label={t('aria')}>
      <h4>
        {t.rich('title', {
          service: catalog.service,
          version: catalog.version,
          mono: (chunks) => <span className="access-mono"><Ltr>{chunks}</Ltr></span>,
        })}
      </h4>
      <ul>
        {catalog.actions.map((action) => (
          <li key={action.name}>
            <span className="access-mono">
              <Ltr>{catalog.service}:{action.name}</Ltr>
            </span>{' '}
            {t('action', { level: action.level, types: action.resource_types.join(', ') })}
            {action.description ? `: ${action.description}` : ''}
          </li>
        ))}
      </ul>
    </section>
  );
}
