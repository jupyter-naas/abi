'use client';

import { Fragment, useCallback, useEffect, useState } from 'react';
import { KeyRound, Pause, Play, Plus, Trash2 } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import { parseDate } from '@/i18n/format';
import { IamAdminError } from '@/lib/iam-admin/api';
import { ConfirmDialog, useConfirm } from '@/components/ui/dialogs';
import type { KeyView, PolicyView, ServiceAccountView } from '@/lib/iam-admin/types';
import type { AccessViewProps, PlatformViewProps } from '../access-props';
import {
  AccessHeaderAction,
  ListHead,
  ListSearch,
  NameCell,
  RowActions,
  rowOpener,
  useAccessBadge,
  useListControls,
  type ListColumn,
} from '../access-list';
import { TablePager, usePagedRows } from '@/components/settings/users-table/table-pager';
import { isServiceAccountPolicy } from '../builtins';
import { OneTimeSecretPanel, useOneTimeSecret } from './one-time-secret';
import './service-accounts.css';

const message = (e: unknown) => (e instanceof IamAdminError ? e.message : String(e));

/** Service accounts (modules, scripts, CI) and their keys. A key's value appears once, when made. */
export function ServiceAccountsView({ api, can, nonce }: PlatformViewProps) {
  const t = useTranslations('access.serviceAccounts');
  const tc = useTranslations('common');
  const [accounts, setAccounts] = useState<ServiceAccountView[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [deleting, setDeleting] = useState<ServiceAccountView | null>(null);
  const deletingName = deleting ? (deleting.name ?? deleting.id) : '';
  const { secret, reveal, dismiss } = useOneTimeSecret();
  // A suspension stops an account at once (the engine's own included): asked first (UX-01).
  const { confirm, dialog: confirmDialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setAccounts((await api.listServiceAccounts()).items);
      setError(null);
    } catch (e) {
      setError(message(e));
    }
  }, [api]);

  // A refresh from the header also forgets a value nobody copied.
  useEffect(() => {
    dismiss();
    void load();
  }, [load, nonce, dismiss]);

  const act = async (run: () => Promise<unknown>) => {
    try {
      await run();
      setError(null);
      await load();
    } catch (e) {
      setError(message(e));
    }
  };

  const openAccount = (id: string) => {
    dismiss();
    setOpen(open === id ? null : id);
  };

  const [creating, setCreating] = useState(false);
  const columns: ListColumn<ServiceAccountView>[] = [
    {
      id: 'name',
      label: t('columns.name'),
      sortBy: (a) => (a.name ?? a.id).toLowerCase(),
      values: (a) => [a.name ?? a.id],
    },
    {
      id: 'kind',
      label: t('columns.kind'),
      sortBy: (a) => a.account_kind,
      values: (a) => [t('accountKind', { kind: a.account_kind })],
    },
    { id: 'status', label: tc('status'), sortBy: (a) => a.status, values: (a) => [t('status', { status: a.status })] },
    { id: 'keys', label: t('columns.keys'), sortBy: (a) => a.active_keys, values: (a) => [String(a.active_keys)] },
  ];
  const list = useListControls(accounts, {
    searchText: (a) => [a.name, a.id, a.account_kind, a.status, t('accountKind', { kind: a.account_kind }), t('status', { status: a.status })],
    columns,
    initialSort: 'name',
  });
  useAccessBadge(accounts?.length ?? null, 'serviceAccount');
  const paged = usePagedRows(list.visible, list.pageKey);

  if (accounts === null) {
    return error ? <p className="access-source-note" role="alert">{error}</p> : <p className="access-empty">{tc('loading')}</p>;
  }

  return (
    <div className="access-sa org-settings-users-main">
      {confirmDialog}
      {can('iam:CreateServiceAccount') && (
        <AccessHeaderAction>
          <button
            type="button"
            className="org-settings-primary-button"
            data-action="create-service-account"
            onClick={() => setCreating(true)}
          >
            <Plus size={16} />
            {t('create')}
          </button>
        </AccessHeaderAction>
      )}
      {error && (
        <div className="org-settings-users-alert" role="alert">
          <span>{error}</span>
        </div>
      )}
      {creating && (
        <form
          className="access-sa-create platform-users-inline"
          onSubmit={(e) => {
            e.preventDefault();
            const value = name.trim();
            if (!value) return;
            void act(async () => {
              await api.createServiceAccount(value);
              setName('');
              setCreating(false);
            });
          }}
        >
          <input
            className="platform-users-input access-input-grow"
            aria-label={t('nameAria')}
            placeholder={t('namePlaceholder')}
            value={name}
            autoFocus
            onChange={(e) => setName(e.target.value)}
          />
          <button type="submit" className="platform-users-button platform-users-button-primary" disabled={!name.trim()}>
            {tc('create')}
          </button>
          <button type="button" className="platform-users-button" onClick={() => setCreating(false)}>
            {tc('cancel')}
          </button>
        </form>
      )}
      <ListSearch
        value={list.search}
        onChange={list.setSearch}
        placeholder={t('searchPlaceholder')}
        label={t('searchLabel')}
        shown={list.visible.length}
        total={accounts.length}
        kind="serviceAccount"
        filtered={list.filtered}
        onClear={list.clear}
      />
      <div className="org-settings-users-table-wrap">
        <table className="org-settings-users-table" aria-label={t('tableAria')}>
          <ListHead columns={columns} controls={list} />
          <tbody>
            {paged.pageRows.map((account) => (
              <Fragment key={account.id}>
                <tr
                  data-service-account={account.name ?? account.id}
                  aria-expanded={open === account.id}
                  title={t('rowTitle')}
                  {...rowOpener(() => openAccount(account.id))}
                >
                  <td>
                    <NameCell name={account.name ?? account.id} detail={account.name ? account.id : undefined} />
                  </td>
                  <td>{t('accountKind', { kind: account.account_kind })}</td>
                  <td>
                    <span
                      className={`platform-users-badge${account.status === 'suspended' ? ' is-deactivated' : ''}`}
                      data-field="status"
                    >
                      {t('status', { status: account.status })}
                    </span>
                  </td>
                  <td>{account.active_keys}</td>
                  <RowActions>
                      <button
                        type="button"
                        className="org-settings-users-edit"
                        data-action="keys"
                        title={open === account.id ? t('hideKeys') : t('showKeys')}
                        aria-label={t('keysOf', { name: account.name ?? account.id })}
                        aria-expanded={open === account.id}
                        onClick={() => openAccount(account.id)}
                      >
                        <KeyRound size={16} />
                      </button>
                      {account.status === 'active' && can('iam:SuspendPrincipal') && (
                        <button
                          type="button"
                          className="org-settings-users-edit"
                          title={t('suspend')}
                          aria-label={t('suspendNamed', { name: account.name ?? account.id })}
                          onClick={() =>
                            void (async () => {
                              const name = account.name ?? account.id;
                              const ok = await confirm({
                                title: t('suspendTitle', { name }),
                                description:
                                  account.account_kind === 'builtin'
                                    ? t('suspendBuiltin', { name })
                                    : t('suspendCustom'),
                                confirmLabel: t('suspend'),
                              });
                              if (ok) await act(() => api.suspend(account.id));
                            })()
                          }
                        >
                          <Pause size={16} />
                        </button>
                      )}
                      {account.status === 'suspended' && can('iam:ResumePrincipal') && (
                        <button
                          type="button"
                          className="org-settings-users-edit"
                          title={t('resume')}
                          aria-label={t('resumeNamed', { name: account.name ?? account.id })}
                          onClick={() => void act(() => api.resume(account.id))}
                        >
                          <Play size={16} />
                        </button>
                      )}
                      {account.account_kind !== 'builtin' && can('iam:DeletePrincipal') && (
                        <button
                          type="button"
                          className="org-settings-users-remove"
                          title={tc('delete')}
                          aria-label={tc('deleteNamed', { name: account.name ?? account.id })}
                          onClick={() => setDeleting(account)}
                        >
                          <Trash2 size={16} />
                        </button>
                      )}
                  </RowActions>
                </tr>
                {open === account.id && (
                  <tr className="access-table-detail">
                    <td colSpan={columns.length + 1}>
                      <KeysPane
                        key={account.id}
                        api={api}
                        can={can}
                        account={account}
                        secret={secret}
                        reveal={reveal}
                        dismiss={dismiss}
                        onChanged={load}
                      />
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
            {accounts.length > 0 && list.visible.length === 0 && (
              <tr>
                <td colSpan={columns.length + 1} className="org-settings-users-no-match">
                  {t('noMatch')}
                </td>
              </tr>
            )}
            {accounts.length === 0 && (
              <tr>
                <td colSpan={columns.length + 1} className="org-settings-users-no-match">
                  {t('empty')}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <TablePager total={list.visible.length} paged={paged} />
      <ConfirmDialog
        open={deleting !== null}
        title={t('deleteConfirm.title')}
        description={t.rich('deleteConfirm.description', {
          name: deletingName,
          strong: (chunks) => <strong>{chunks}</strong>,
        })}
        confirmText={deletingName}
        confirmLabel={t('deleteConfirm.confirm')}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (!deleting) return;
          setDeleting(null);
          if (open === deleting.id) setOpen(null);
          void act(() => api.deleteServiceAccount(deleting.id));
        }}
      />
      <ServiceAccountPolicies api={api} can={can} nonce={nonce} />
    </div>
  );
}

/** How many pages of policies are read to find the service accounts'. */
const MAX_POLICY_PAGES = 10;

/**
 * The policies of the service accounts, read-only: IAM's own (Nexus API, Engine, Engine job,
 * Built-in IdP, Module bootstrap) and each module's approved manifest ("Module <m>"). They are
 * listed here only, never on Policies nor as a policy to attach to a person or a group.
 */
export function ServiceAccountPolicies({ api, can, nonce }: PlatformViewProps) {
  const t = useTranslations('access.serviceAccounts.policies');
  const tCommon = useTranslations('common');
  const [policies, setPolicies] = useState<PolicyView[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const lists = can('iam:ListPolicies');

  useEffect(() => {
    if (!lists) return;
    let cancelled = false;
    (async () => {
      const found: PolicyView[] = [];
      let after: string | undefined;
      for (let page = 0; page < MAX_POLICY_PAGES; page += 1) {
        const read = await api.listPolicies(after);
        found.push(...read.items.filter((p) => isServiceAccountPolicy(p.id)));
        if (!read.next_after) break;
        after = read.next_after;
      }
      return found.sort((a, b) => a.name.localeCompare(b.name));
    })().then(
      (found) => !cancelled && setPolicies(found),
      () => !cancelled && setPolicies([]),
    );
    return () => {
      cancelled = true;
    };
  }, [api, lists, nonce]);

  if (!lists || !policies || policies.length === 0) return null;
  return (
    <section className="access-sa-policies" aria-label={t('title')} data-service-account-policies="">
      <h3 className="access-sa-policies-title">{t('title')}</h3>
      <p className="access-empty">{t('intro')}</p>
      <table className="org-settings-users-table" aria-label={t('title')}>
        <thead>
          <tr>
            <th>{tCommon('policy')}</th>
            <th>{t('statements')}</th>
          </tr>
        </thead>
        <tbody>
          {policies.map((policy) => (
            <Fragment key={policy.id}>
              <tr data-sa-policy={policy.id} {...rowOpener(() => setOpen(open === policy.id ? null : policy.id))}>
                <td>
                  <NameCell name={policy.name} />
                </td>
                <td>{policy.document.statements.length}</td>
              </tr>
              {open === policy.id && (
                <tr data-sa-policy-document={policy.id}>
                  <td colSpan={2}>
                    {policy.description && <p dir="auto" className="access-empty own-direction">{policy.description}</p>}
                    <pre className="access-sa-policy-document">{JSON.stringify(policy.document, null, 2)}</pre>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function KeysPane({
  api,
  can,
  account,
  secret,
  reveal,
  dismiss,
  onChanged,
}: Pick<AccessViewProps, 'api' | 'can'> & {
  account: ServiceAccountView;
  secret: ReturnType<typeof useOneTimeSecret>['secret'];
  reveal: ReturnType<typeof useOneTimeSecret>['reveal'];
  dismiss: () => void;
  onChanged: () => Promise<void>;
}) {
  const t = useTranslations('access.serviceAccounts.keys');
  const tc = useTranslations('common');
  const format = useFormatter();
  const when = (value: string | null) => {
    const date = parseDate(value);
    return date ? format.dateTime(date, { dateStyle: 'short' }) : '–';
  };
  const [keys, setKeys] = useState<KeyView[] | null>(null);
  const [description, setDescription] = useState('');
  const [error, setError] = useState<string | null>(null);
  // Rotating or revoking a key stops what uses it: asked first (UX-01).
  const { confirm, dialog: confirmDialog } = useConfirm();

  const load = useCallback(async () => {
    try {
      setKeys((await api.listKeys(account.id)).items);
      setError(null);
    } catch (e) {
      setError(message(e));
    }
  }, [api, account.id]);

  useEffect(() => {
    void load();
    // Leaving this account forgets a value nobody copied.
    return () => dismiss();
  }, [load, dismiss]);

  const label = account.name ?? account.id;
  const run = async (call: () => Promise<{ key: KeyView; value: string } | unknown>, title?: string) => {
    try {
      const result = await call();
      if (title && result && typeof result === 'object' && 'value' in result) {
        reveal(title, (result as { value: string }).value);
      }
      setError(null);
      await load();
      await onChanged();
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <div className="access-sa-keys" data-keys-of={label}>
      {confirmDialog}
      {error && <p className="access-source-note" role="alert">{error}</p>}
      {secret && <OneTimeSecretPanel secret={secret} onClose={dismiss} />}
      {can('iam:CreateKey') && account.status === 'active' && (
        <form
          className="access-sa-create"
          onSubmit={(e) => {
            e.preventDefault();
            void run(
              () => api.createKey(account.id, { description: description.trim() }),
              t('newTitle', { name: label }),
            ).then(() => setDescription(''));
          }}
        >
          <input
            className="access-input access-input-grow"
            aria-label={t('descriptionAria')}
            placeholder={t('descriptionPlaceholder')}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
          <button type="submit" className="access-button access-button-primary">
            {t('create')}
          </button>
        </form>
      )}
      <table className="access-table access-table-nested">
        <thead>
          <tr>
            <th>{tc('key')}</th>
            <th>{tc('description')}</th>
            <th>{tc('created')}</th>
            <th>{t('expires')}</th>
            <th>{t('lastUsed')}</th>
            <th>{tc('status')}</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {(keys ?? []).map((key) => (
            <tr key={key.id} className="access-table-row" data-key-id={key.id}>
              <td className="access-mono"><Ltr>{key.prefix}</Ltr></td>
              <td>{key.description || '–'}</td>
              <td>{when(key.created_at)}</td>
              <td>{when(key.expires_at)}</td>
              <td>{when(key.last_used_at)}</td>
              <td>{t('status', { status: key.status })}</td>
              <td className="access-sa-row-actions">
                {key.status === 'active' && can('iam:CreateKey') && can('iam:RevokeKey') && (
                  <button
                    type="button"
                    className="access-button"
                    aria-label={t('rotateNamed', { prefix: key.prefix })}
                    onClick={() =>
                      void (async () => {
                        const ok = await confirm({
                          title: t('rotateTitle', { prefix: key.prefix }),
                          description: t('rotateDescription'),
                          confirmLabel: t('rotate'),
                        });
                        if (ok) await run(() => api.rotateKey(account.id, key.id), t('rotatedTitle', { name: label }));
                      })()
                    }
                  >
                    {t('rotate')}
                  </button>
                )}
                {key.status === 'active' && can('iam:RevokeKey') && (
                  <button
                    type="button"
                    className="access-button"
                    aria-label={t('revokeNamed', { prefix: key.prefix })}
                    onClick={() =>
                      void (async () => {
                        const ok = await confirm({
                          title: t('revokeTitle', { prefix: key.prefix }),
                          description: t('revokeDescription'),
                          confirmLabel: tc('revoke'),
                        });
                        if (ok) await run(() => api.revokeKey(account.id, key.id));
                      })()
                    }
                  >
                    {tc('revoke')}
                  </button>
                )}
              </td>
            </tr>
          ))}
          {keys !== null && keys.length === 0 && (
            <tr>
              <td colSpan={7} className="access-empty">{t('none')}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
