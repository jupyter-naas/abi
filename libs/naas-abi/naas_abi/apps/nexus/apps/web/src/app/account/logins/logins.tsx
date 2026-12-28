'use client';

import { useCallback, useEffect, useState } from 'react';
import { Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import {
  CLAUDE_CODE_TOKEN,
  LOGINS_NOT_OFFERED,
  type Login,
  type LoginList,
  LoginsError,
  addLogin,
  listLogins,
  moveEntry,
  orderOf,
  refreshLoginUsage,
  removeLogin,
  renameLogin,
  replaceToken,
  setLoginOrder,
  withOrganisation,
} from '@/lib/agent-logins';
import { AccountPageHeader } from '../components/account-page-header';
import { AccountSectionCard } from '../components/account-section-card';
import { AddLoginForm, type Editing, LoginsTable, OrderPanel } from './logins-view';
import '../api-keys/api-keys.css';
import './logins.css';

// The page reads the logins again this often: the usage moves while one works.
const REFRESH_MS = 60_000;

function messageOf(error: unknown, fallback: Message): string {
  return error instanceof LoginsError || error instanceof Error ? error.message : translate(fallback);
}

export default function LoginsPage() {
  const t = useTranslations('account.logins');
  const tCommon = useTranslations('common');
  const [list, setList] = useState<LoginList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // The platform does not offer own logins: nothing to add, nothing to load again.
  const [notOffered, setNotOffered] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [addBusy, setAddBusy] = useState(false);
  const [editing, setEditing] = useState<Editing>(null);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [orderBusy, setOrderBusy] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async (refresh = false) => {
    setLoadError(null);
    try {
      setList(await listLogins({ refresh }));
      setNotOffered(false);
      setNow(Date.now());
    } catch (failure) {
      if (failure instanceof LoginsError && failure.code === LOGINS_NOT_OFFERED) {
        setList(null);
        setAdding(false);
        setNotOffered(true);
      }
      setLoadError(messageOf(failure, msg('account.logins.errors.load')));
    }
  }, []);

  useEffect(() => {
    void load(true);
    const refresh = setInterval(() => void load(true), REFRESH_MS);
    return () => clearInterval(refresh);
  }, [load]);

  const put = (login: Login) =>
    setList((current) =>
      current
        ? { ...current, logins: current.logins.map((x) => (x.id === login.id ? login : x)) }
        : current,
    );

  const act = async (id: string, fallback: Message, run: () => Promise<void>) => {
    setError(null);
    setBusyId(id);
    try {
      await run();
    } catch (failure) {
      setError(messageOf(failure, fallback));
    } finally {
      setBusyId(null);
    }
  };

  const handleAdd = async (name: string, token: string) => {
    if (!list) return;
    setError(null);
    setAddBusy(true);
    try {
      await addLogin({
        kind: CLAUDE_CODE_TOKEN,
        name,
        token,
        acknowledged: list.acknowledgement.version,
      });
      setAdding(false);
      await load();
    } catch (failure) {
      setError(messageOf(failure, msg('account.logins.errors.add')));
    } finally {
      setAddBusy(false);
    }
  };

  const changeOrder = async (entries: string[]) => {
    setError(null);
    setOrderBusy(true);
    try {
      const order = await setLoginOrder(CLAUDE_CODE_TOKEN, entries);
      setList((current) =>
        current ? { ...current, orders: { ...current.orders, [order.kind]: order.entries } } : current,
      );
    } catch (failure) {
      setError(messageOf(failure, msg('account.logins.errors.order')));
    } finally {
      setOrderBusy(false);
    }
  };

  const entries = list ? orderOf(list, CLAUDE_CODE_TOKEN) : [];

  return (
    <div className="account-api-keys-page">
      <AccountPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
        actions={
          notOffered ? undefined : (
            <button
              onClick={() => setAdding(true)}
              disabled={adding || list === null}
              className="account-api-keys-create-button"
            >
              <Plus size={16} />
              {t('add')}
            </button>
          )
        }
      />

      {error && (
        <p role="alert" className="account-api-keys-error">
          {error}
        </p>
      )}

      {adding && list && (
        <AddLoginForm
          acknowledgement={list.acknowledgement}
          busy={addBusy}
          onAdd={(name, token) => void handleAdd(name, token)}
          onCancel={() => setAdding(false)}
        />
      )}

      <AccountSectionCard flush overflowHidden>
        {loadError ? (
          <div className="account-api-keys-empty">
            <p role="alert" className="account-api-keys-error">
              {loadError}
            </p>
            {!notOffered && (
              <button onClick={() => void load()} className="account-api-keys-create-form-cancel">
                {tCommon('tryAgain')}
              </button>
            )}
          </div>
        ) : list === null ? (
          <div className="account-api-keys-empty" aria-busy="true">
            <p className="account-api-keys-empty-text">{t('loading')}</p>
          </div>
        ) : (
          <LoginsTable
            logins={list.logins}
            editing={editing}
            confirmingId={confirmingId}
            busyId={busyId}
            now={now}
            onEdit={setEditing}
            onAskRemove={setConfirmingId}
            onCancelRemove={() => setConfirmingId(null)}
            onRemove={(id) =>
              void act(id, msg('account.logins.errors.remove'), async () => {
                await removeLogin(id);
                setConfirmingId(null);
                await load();
              })
            }
            onRefresh={(id) =>
              void act(id, msg('account.logins.errors.usage'), async () => {
                put(await refreshLoginUsage(id));
                setNow(Date.now());
              })
            }
            onRename={(id, name) =>
              void act(id, msg('account.logins.errors.rename'), async () => {
                put(await renameLogin(id, name));
                setEditing(null);
              })
            }
            onReplace={(id, token) =>
              void act(id, msg('account.logins.errors.replace'), async () => {
                put(await replaceToken(id, token));
                setEditing(null);
              })
            }
          />
        )}
      </AccountSectionCard>

      {list && list.logins.length > 0 && (
        <OrderPanel
          entries={entries}
          logins={list.logins}
          busy={orderBusy}
          onMove={(index, by) => void changeOrder(moveEntry(entries, index, by))}
          onOrganisation={(on) => void changeOrder(withOrganisation(entries, on))}
        />
      )}

      <div className="account-api-keys-usage">
        <h3 className="account-api-keys-usage-title">{t('about.title')}</h3>
        <p className="account-api-keys-usage-description">
          {t('about.text')}
        </p>
      </div>
    </div>
  );
}
