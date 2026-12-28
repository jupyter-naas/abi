/**
 * Web push on this device: what the browser offers, what state "This device" is in,
 * and turning push on and off. The service worker (`/sw.js`) is registered only when
 * the user turns push on, never at page load.
 *
 * iOS and iPadOS offer push only to a site added to the Home Screen and opened from
 * there; Safari outside it has no PushManager at all.
 */
import { msg, translate, UserError, type Message } from '@/i18n/message';
import { authFetch } from '@/stores/auth';
import {
  fetchDevices,
  fetchVapidKey,
  registerDevice,
  removeDevice,
  NotificationsError,
  type Fetcher,
  type PushDevice,
} from './api';
import { rememberPushEndpoint } from './push-endpoint';

export type DeviceState = 'unsupported' | 'ios-needs-home-screen' | 'blocked' | 'off' | 'on';

export type DeviceInputs = {
  /** `serviceWorker` in navigator, `PushManager` and `Notification` in window. */
  supported: boolean;
  isIOS: boolean;
  /** Opened from the Home Screen (or installed as an app). */
  standalone: boolean;
  permission: NotificationPermission | null;
  /** The browser holds a push subscription for this site. */
  subscribed: boolean;
  /** The server knows that subscription, made with its current key. */
  known: boolean;
};

export function deviceState(inputs: DeviceInputs): DeviceState {
  // Before `unsupported`: Safari outside the Home Screen has no PushManager.
  if (inputs.isIOS && !inputs.standalone) return 'ios-needs-home-screen';
  if (!inputs.supported) return 'unsupported';
  if (inputs.permission === 'denied') return 'blocked';
  if (inputs.subscribed && inputs.known) return 'on';
  return 'off';
}

/** What "This device" says in each state. ``name``: the platform's name. */
export function deviceStateText(state: DeviceState, name: string): string {
  switch (state) {
    case 'ios-needs-home-screen':
      return translate(msg('account.notifications.devices.state.homeScreen', { name }));
    case 'unsupported':
      return translate(msg('account.notifications.devices.state.unsupported'));
    case 'blocked':
      return translate(msg('account.notifications.devices.state.blocked'));
    case 'on':
      return translate(msg('account.notifications.devices.state.on'));
    case 'off':
      return translate(msg('account.notifications.devices.state.off'));
  }
}

/** iPhone, iPad, iPod, and an iPad on iPadOS, which says it is a Mac but has a touch screen. */
export function isIOSDevice(userAgent: string, maxTouchPoints = 0): boolean {
  if (/iPhone|iPad|iPod/.test(userAgent)) return true;
  return /Macintosh/.test(userAgent) && maxTouchPoints > 1;
}

function browserName(ua: string): string | null {
  if (/Edg(e|A|iOS)?\//.test(ua)) return 'Edge';
  if (/OPR\/|Opera/.test(ua)) return 'Opera';
  if (/SamsungBrowser\//.test(ua)) return 'Samsung Internet';
  if (/Firefox\/|FxiOS\//.test(ua)) return 'Firefox';
  if (/Chrome\/|CriOS\/|Chromium\//.test(ua)) return 'Chrome';
  if (/Safari\//.test(ua)) return 'Safari';
  return null;
}

function systemName(ua: string, maxTouchPoints: number): string | null {
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && maxTouchPoints > 1)) return 'iPadOS';
  if (/iPhone|iPod/.test(ua)) return 'iOS';
  if (/Android/.test(ua)) return 'Android';
  if (/CrOS/.test(ua)) return 'ChromeOS';
  if (/Windows/.test(ua)) return 'Windows';
  if (/Macintosh|Mac OS X/.test(ua)) return 'macOS';
  if (/Linux/.test(ua)) return 'Linux';
  return null;
}

/** A name for this device in the list: "Chrome on macOS", "Safari on iOS". */
export function deviceLabel(userAgent: string, maxTouchPoints = 0): string {
  const browser = browserName(userAgent);
  const system = systemName(userAgent, maxTouchPoints);
  if (browser && system) return translate(msg('account.notifications.devices.browserOnSystem', { browser, system }));
  return browser ?? system ?? translate(msg('account.notifications.devices.browser'));
}

/** A base64url string (the server's key) as the bytes `pushManager.subscribe` takes. */
export function base64UrlToUint8Array(value: string): Uint8Array<ArrayBuffer> {
  const base64 = value.replace(/-/g, '+').replace(/_/g, '/');
  const padded = base64 + '='.repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = new Uint8Array(new ArrayBuffer(binary.length));
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

/** Whether a subscription was made with this key. */
export function sameKey(current: ArrayBuffer | null | undefined, key: Uint8Array): boolean {
  if (!current) return false;
  const bytes = new Uint8Array(current);
  if (bytes.length !== key.length) return false;
  return bytes.every((byte, i) => byte === key[i]);
}

/** What this browser offers and says, read without asking anything or registering. */
export function readEnvironment(): Omit<DeviceInputs, 'subscribed' | 'known'> {
  if (typeof window === 'undefined') {
    return { supported: false, isIOS: false, standalone: false, permission: null };
  }
  const nav = navigator as Navigator & { standalone?: boolean };
  return {
    supported: 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window,
    isIOS: isIOSDevice(navigator.userAgent, navigator.maxTouchPoints),
    standalone: window.matchMedia?.('(display-mode: standalone)').matches === true || nav.standalone === true,
    permission: 'Notification' in window ? Notification.permission : null,
  };
}

/** This browser's push subscription for this site, if a worker was registered before. */
export async function currentSubscription(): Promise<PushSubscription | null> {
  if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return null;
  try {
    const registration = await navigator.serviceWorker.getRegistration('/');
    const subscription = (await registration?.pushManager?.getSubscription()) ?? null;
    rememberPushEndpoint(subscription?.endpoint ?? null);
    return subscription;
  } catch {
    return null;
  }
}

/** Push could not be turned on: why, in words for the user. */
export class PushError extends UserError {
  constructor(text: Message) {
    super(text);
    this.name = 'PushError';
  }
}

/**
 * Turn push on for this device. Call it from a click: the permission prompt must
 * come from the user's gesture (iOS refuses it otherwise).
 */
export async function turnOnPush(fetcher: Fetcher = authFetch): Promise<PushDevice> {
  const permission = await Notification.requestPermission();
  if (permission === 'denied') throw new PushError(msg('account.notifications.devices.errors.blocked'));
  if (permission !== 'granted') throw new PushError(msg('account.notifications.devices.errors.allow'));

  await navigator.serviceWorker.register('/sw.js', { scope: '/' });
  const registration = await navigator.serviceWorker.ready;

  const key = await fetchVapidKey(fetcher);
  if (!key) throw new PushError(msg('account.notifications.devices.errors.notSetUp'));
  const applicationServerKey = base64UrlToUint8Array(key);

  let subscription = await registration.pushManager.getSubscription();
  if (subscription && !(await reusable(subscription, applicationServerKey, fetcher))) {
    await subscription.unsubscribe();
    subscription = null;
  }
  if (!subscription) {
    subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey });
  }

  const json = subscription.toJSON();
  if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) {
    throw new PushError(msg('account.notifications.devices.errors.incomplete'));
  }
  const device = await registerDevice(
    {
      endpoint: json.endpoint,
      keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
      label: deviceLabel(navigator.userAgent, navigator.maxTouchPoints),
    },
    fetcher,
  );
  rememberPushEndpoint(json.endpoint);
  return device;
}

/** Remove one of the caller's devices; one already gone is fine. */
async function forgetDevice(id: string, fetcher: Fetcher): Promise<void> {
  try {
    await removeDevice(id, fetcher);
  } catch (error) {
    if (!(error instanceof NotificationsError && error.status === 404)) throw error;
  }
}

/**
 * Whether the browser's subscription can be used again for the caller: only when the
 * server lists it as the caller's own device (`current`) and it was made with the
 * server's key. Another person's subscription on a shared browser, or one the caller
 * removed, gets a new endpoint, so one endpoint never serves two people. One made with
 * an older key cannot be used: its device row goes too.
 */
async function reusable(
  subscription: PushSubscription,
  applicationServerKey: Uint8Array,
  fetcher: Fetcher,
): Promise<boolean> {
  const mine = (await fetchDevices(subscription.endpoint, fetcher)).find((device) => device.current);
  if (!mine) return false;
  if (sameKey(subscription.options.applicationServerKey, applicationServerKey)) return true;
  await forgetDevice(mine.id, fetcher);
  return false;
}

/** The browser drops its subscription; never rejects. Once dropped, the push service
 *  answers 404/410 for the endpoint, and the server removes a device it still has. */
async function dropSubscription(subscription: PushSubscription): Promise<void> {
  rememberPushEndpoint(null);
  try {
    await subscription.unsubscribe();
  } catch {
    // Nothing more to do here.
  }
}

/**
 * At sign-out, after the logout request has gone: the browser drops the subscription, so
 * the pushes of the person signing out stop showing on this machine. The server forgot
 * the device in the logout request itself (`rememberedPushEndpoint`), so this step sends
 * nothing to the server: the session is ending.
 */
export async function releasePush(): Promise<void> {
  const subscription = await currentSubscription();
  if (subscription) await dropSubscription(subscription);
}

/**
 * Turn push off for this device: the server forgets it, then the browser drops it. The
 * browser drops it also when the server step fails (the feature was just turned off, the
 * server is down, no network): push must stop on this device all the same.
 */
export async function turnOffPush(fetcher: Fetcher = authFetch): Promise<void> {
  const subscription = await currentSubscription();
  if (!subscription) return;
  try {
    const mine = (await fetchDevices(subscription.endpoint, fetcher)).find((device) => device.current);
    if (mine) await forgetDevice(mine.id, fetcher);
  } catch {
    // The push service's 404/410 removes the device at its next push.
  }
  await dropSubscription(subscription);
}
