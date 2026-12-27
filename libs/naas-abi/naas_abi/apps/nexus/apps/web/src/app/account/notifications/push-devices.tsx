'use client';

import { useCallback, useEffect, useState } from 'react';
import { BellOff, BellRing, Send, Smartphone, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { formatter, mediumDate } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useTenant } from '@/contexts/tenant-context';
import { fetchDevices, removeDevice, sendTest, type PushDevice } from '@/lib/notifications/api';
import {
  currentSubscription,
  deviceState,
  deviceStateText,
  readEnvironment,
  turnOffPush,
  turnOnPush,
  type DeviceState,
} from '@/lib/notifications/push';
import { DEFAULT_APP_NAME } from '@/lib/web-manifest';

const messageOf = (error: unknown, fallback: Message) => (error instanceof Error ? error.message : translate(fallback));

function formatDate(value: string | null): string {
  if (!value) return translate(msg('common.never'));
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? translate(msg('common.never')) : mediumDate(formatter(), date);
}

type Busy = 'on' | 'off' | 'test' | null;

/** "This device" (push on this browser) and the list of the user's devices. */
export function PushDevices() {
  const t = useTranslations('account.notifications.devices');
  const tCommon = useTranslations('common');
  const tenant = useTenant();
  const platformName = tenant.name?.trim() || DEFAULT_APP_NAME;
  const [state, setState] = useState<DeviceState | null>(null);
  const [devices, setDevices] = useState<PushDevice[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);

  // Read in the browser only: the server render knows nothing of this device.
  const load = useCallback(async () => {
    const environment = readEnvironment();
    const subscription = await currentSubscription();
    try {
      const list = await fetchDevices(subscription?.endpoint ?? null);
      setDevices(list);
      setLoadError(null);
      setState(
        deviceState({
          ...environment,
          subscribed: subscription !== null,
          known: list.some((device) => device.current && !device.stale),
        }),
      );
    } catch (error) {
      setLoadError(messageOf(error, msg('account.notifications.devices.errors.load')));
      setState(deviceState({ ...environment, subscribed: subscription !== null, known: false }));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (kind: Exclude<Busy, null>, action: () => Promise<unknown>, done?: string) => {
    setBusy(kind);
    setActionError(null);
    try {
      await action();
      if (done) toast.success(done);
    } catch (error) {
      setActionError(messageOf(error, msg('account.notifications.devices.errors.action')));
    } finally {
      setBusy(null);
      void load();
    }
  };

  const remove = async (device: PushDevice) => {
    setRemoving(device.id);
    setActionError(null);
    try {
      // This browser's own: drop the browser's subscription too.
      if (device.current) await turnOffPush();
      else await removeDevice(device.id);
    } catch (error) {
      setActionError(messageOf(error, msg('account.notifications.devices.errors.remove')));
    } finally {
      setRemoving(null);
      void load();
    }
  };

  const canTurnOn = state === 'off';
  return (
    <>
      <Card
        title={t('thisDevice')}
        description={t('thisDeviceHint')}
        actions={
          <>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void run('test', sendTest, t('testSent'))}
              disabled={busy !== null}
            >
              {busy === 'test' ? <Spinner size={14} /> : <Send size={14} />}
              {t('test')}
            </Button>
            {state === 'on' ? (
              <Button size="sm" variant="secondary" onClick={() => void run('off', turnOffPush)} disabled={busy !== null}>
                {busy === 'off' ? <Spinner size={14} /> : <BellOff size={14} />}
                {t('turnOff')}
              </Button>
            ) : canTurnOn ? (
              <Button size="sm" onClick={() => void run('on', turnOnPush, t('turnedOn'))} disabled={busy !== null}>
                {busy === 'on' ? <Spinner size={14} /> : <BellRing size={14} />}
                {t('turnOn')}
              </Button>
            ) : null}
          </>
        }
      >
        <div className="account-notifications-device">
          {state === null ? (
            <Loading label={t('checking')} className="account-notifications-device-loading" />
          ) : (
            <p className="account-notifications-device-state" data-device-state={state}>
              {deviceStateText(state, platformName)}
            </p>
          )}
          {actionError ? <Notice tone="error">{actionError}</Notice> : null}
        </div>
      </Card>

      <Card title={t('yours')} description={t('yoursHint')} flush>
        {loadError ? (
          <div className="account-notifications-devices-error">
            <Notice tone="error">{loadError}</Notice>
          </div>
        ) : devices === null ? (
          <Loading label={t('loading')} />
        ) : devices.length === 0 ? (
          <EmptyState icon={<Smartphone size={20} />} title={t('empty')} description={t('emptyHint')} />
        ) : (
          <ul className="account-notifications-devices">
            {devices.map((device) => (
              <li key={device.id} className="account-notifications-device-row" data-device={device.id}>
                <div className="account-notifications-device-text">
                  <p className="account-notifications-device-label">
                    {device.label || t('browser')}
                    {device.current ? <Badge variant="primary">{t('thisDevice')}</Badge> : null}
                    {device.stale ? <Badge variant="warning">{t('turnOnAgain')}</Badge> : null}
                  </p>
                  <p className="account-notifications-device-meta">
                    {t('seen', { added: formatDate(device.added_at), lastSuccess: formatDate(device.last_success_at) })}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  onClick={() => void remove(device)}
                  disabled={removing !== null}
                  aria-label={t('remove', { device: device.label || t('thisDeviceInline') })}
                >
                  {removing === device.id ? <Spinner size={14} /> : <Trash2 size={14} />}
                  {tCommon('remove')}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
