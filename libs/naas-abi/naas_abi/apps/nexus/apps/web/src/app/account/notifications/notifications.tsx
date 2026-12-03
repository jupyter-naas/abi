'use client';

import { useCallback, useEffect, useState } from 'react';
import { Bell, BellOff, Mail, Save } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { fetchPreferences, NotificationsError, type NotificationCategory } from '@/lib/notifications/api';
import {
  CATEGORY_DESCRIPTIONS,
  isDirty,
  loadedForm,
  saveForm,
  toggled,
  type Channel,
  type PreferencesForm,
} from '@/lib/notifications/preferences';
import { AccountPageHeader } from '../components/account-page-header';
import { AccountToggle } from '../components/account-toggle';
import { PushDevices } from './push-devices';
import './notifications.css';

type Status = 'loading' | 'off' | 'error' | 'ready';

const messageOf = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);

export default function NotificationsPage() {
  const [status, setStatus] = useState<Status>('loading');
  const [loadError, setLoadError] = useState<string | null>(null);
  const [form, setForm] = useState<PreferencesForm>(() => loadedForm([]));
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setStatus('loading');
    try {
      setForm(loadedForm(await fetchPreferences()));
      setStatus('ready');
    } catch (error) {
      if (error instanceof NotificationsError && error.off) {
        setStatus('off');
        return;
      }
      setLoadError(messageOf(error, 'Could not load your preferences.'));
      setStatus('error');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Save stays faded until a switch differs from what was last loaded or saved.
  const dirty = isDirty(form);

  const toggle = (id: NotificationCategory, channel: Channel) => {
    setSaveError(null);
    setForm((current) => toggled(current, id, channel));
  };

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      setForm(await saveForm(form));
      toast.success('Preferences saved');
    } catch (error) {
      setSaveError(messageOf(error, 'Could not save your preferences.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="account-notifications-page">
      <AccountPageHeader title="Notifications" subtitle="Choose how you want to be notified" />

      {status === 'loading' ? (
        <Loading label="Loading preferences…" />
      ) : status === 'off' ? (
        <EmptyState
          framed
          icon={<BellOff size={20} />}
          title="Notifications are not offered here"
          description="This platform does not send notifications."
        />
      ) : status === 'error' ? (
        <Notice tone="error">
          <div className="account-notifications-load-error">
            <span>{loadError}</span>
            <Button size="sm" variant="secondary" onClick={() => void load()}>
              Try again
            </Button>
          </div>
        </Notice>
      ) : (
        <>
          <Card flush>
            <table className="account-notifications-table">
              <thead>
                <tr className="account-notifications-table-head-row">
                  <th className="account-notifications-table-head-cell">Notification</th>
                  <th className="account-notifications-table-head-cell account-notifications-table-head-cell-center">
                    <div className="account-notifications-column-heading">
                      <Mail size={16} />
                      Email
                    </div>
                  </th>
                  <th className="account-notifications-table-head-cell account-notifications-table-head-cell-center">
                    <div className="account-notifications-column-heading">
                      <Bell size={16} />
                      Push
                    </div>
                  </th>
                </tr>
              </thead>
              <tbody>
                {form.draft.map((category) => (
                  <tr key={category.id} className="account-notifications-table-row" data-category={category.id}>
                    <td className="account-notifications-table-cell">
                      <p className="account-notifications-setting-label">{category.label}</p>
                      <p className="account-notifications-setting-description">
                        {CATEGORY_DESCRIPTIONS[category.id] ?? ''}
                      </p>
                    </td>
                    <td className="account-notifications-table-cell account-notifications-table-cell-center">
                      <AccountToggle
                        checked={category.email}
                        onChange={() => toggle(category.id, 'email')}
                        aria-label={`Email notifications for ${category.label}`}
                      />
                    </td>
                    <td className="account-notifications-table-cell account-notifications-table-cell-center">
                      <AccountToggle
                        checked={category.push}
                        onChange={() => toggle(category.id, 'push')}
                        aria-label={`Push notifications for ${category.label}`}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>

          {saveError ? <Notice tone="error">{saveError}</Notice> : null}

          <div className="account-notifications-actions">
            <Button onClick={() => void handleSave()} disabled={!dirty || saving}>
              {saving ? <Spinner size={16} /> : <Save size={16} />}
              {saving ? 'Saving…' : 'Save preferences'}
            </Button>
          </div>

          <PushDevices />
        </>
      )}
    </div>
  );
}
