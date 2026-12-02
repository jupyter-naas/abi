'use client';

import { useCallback, useEffect, useState } from 'react';
import { BellOff, BellRing, Send, Smartphone, Trash2 } from 'lucide-react';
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

const messageOf = (error: unknown, fallback: string) => (error instanceof Error ? error.message : fallback);

function formatDate(value: string | null): string {
  if (!value) return 'Never';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Never' : date.toLocaleDateString();
}

type Busy = 'on' | 'off' | 'test' | null;

/** "This device" (push on this browser) and the list of the user's devices. */
export function PushDevices() {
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
      setLoadError(messageOf(error, 'Could not load your devices.'));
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
      setActionError(messageOf(error, 'Something went wrong.'));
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
      setActionError(messageOf(error, 'Could not remove the device.'));
    } finally {
      setRemoving(null);
      void load();
    }
  };

  const canTurnOn = state === 'off';
  return (
    <>
      <Card
        title="This device"
        description="Push notifications reach this browser even when the page is closed."
        actions={
          <>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void run('test', sendTest, 'Test notification sent')}
              disabled={busy !== null}
            >
              {busy === 'test' ? <Spinner size={14} /> : <Send size={14} />}
              Send a test
            </Button>
            {state === 'on' ? (
              <Button size="sm" variant="secondary" onClick={() => void run('off', turnOffPush)} disabled={busy !== null}>
                {busy === 'off' ? <Spinner size={14} /> : <BellOff size={14} />}
                Turn off
              </Button>
            ) : canTurnOn ? (
              <Button size="sm" onClick={() => void run('on', turnOnPush, 'Push is on for this device')} disabled={busy !== null}>
                {busy === 'on' ? <Spinner size={14} /> : <BellRing size={14} />}
                Turn on push
              </Button>
            ) : null}
          </>
        }
      >
        <div className="account-notifications-device">
          {state === null ? (
            <Loading label="Checking this device…" className="account-notifications-device-loading" />
          ) : (
            <p className="account-notifications-device-state" data-device-state={state}>
              {deviceStateText(state, platformName)}
            </p>
          )}
          {actionError ? <Notice tone="error">{actionError}</Notice> : null}
        </div>
      </Card>

      <Card title="Your devices" description="Every browser where you turned push on." flush>
        {loadError ? (
          <div className="account-notifications-devices-error">
            <Notice tone="error">{loadError}</Notice>
          </div>
        ) : devices === null ? (
          <Loading label="Loading devices…" />
        ) : devices.length === 0 ? (
          <EmptyState icon={<Smartphone size={20} />} title="No devices yet" description="Turn on push on a device to list it here." />
        ) : (
          <ul className="account-notifications-devices">
            {devices.map((device) => (
              <li key={device.id} className="account-notifications-device-row" data-device={device.id}>
                <div className="account-notifications-device-text">
                  <p className="account-notifications-device-label">
                    {device.label || 'Browser'}
                    {device.current ? <Badge variant="primary">This device</Badge> : null}
                    {device.stale ? <Badge variant="warning">Turn push on again</Badge> : null}
                  </p>
                  <p className="account-notifications-device-meta">
                    Added {formatDate(device.added_at)} · Last success {formatDate(device.last_success_at)}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  onClick={() => void remove(device)}
                  disabled={removing !== null}
                  aria-label={`Remove ${device.label || 'this device'}`}
                >
                  {removing === device.id ? <Spinner size={14} /> : <Trash2 size={14} />}
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
