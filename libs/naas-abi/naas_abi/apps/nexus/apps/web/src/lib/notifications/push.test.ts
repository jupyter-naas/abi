// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/stores/auth', () => ({ authFetch: vi.fn() }));

import { base64UrlToUint8Array, deviceLabel, deviceState, deviceStateText, isIOSDevice, sameKey, type DeviceInputs } from './push';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const UA = {
  iphone:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1',
  ipadAsMac:
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15',
  chromeMac:
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
  edgeWindows:
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0',
  firefoxLinux: 'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0',
  chromeAndroid:
    'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
  chromeIphone:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1',
};

const desktop: DeviceInputs = {
  supported: true,
  isIOS: false,
  standalone: false,
  permission: 'default',
  subscribed: false,
  known: false,
};

describe('deviceState', () => {
  it('asks an iPhone outside the Home Screen to add it there, before anything else', () => {
    // Safari outside the Home Screen has no PushManager: not "unsupported".
    expect(deviceState({ ...desktop, isIOS: true, standalone: false, supported: false })).toBe('ios-needs-home-screen');
  });

  it('lets an iPhone opened from the Home Screen turn push on', () => {
    expect(deviceState({ ...desktop, isIOS: true, standalone: true })).toBe('off');
    expect(deviceState({ ...desktop, isIOS: true, standalone: true, permission: 'granted', subscribed: true, known: true })).toBe('on');
  });

  it('treats an iPad that says it is a Mac as iOS', () => {
    expect(isIOSDevice(UA.ipadAsMac, 5)).toBe(true);
    expect(isIOSDevice(UA.ipadAsMac, 0)).toBe(false);
    expect(isIOSDevice(UA.iphone)).toBe(true);
    expect(isIOSDevice(UA.chromeMac, 0)).toBe(false);
    const inputs = { ...desktop, isIOS: isIOSDevice(UA.ipadAsMac, 5), supported: false };
    expect(deviceState(inputs)).toBe('ios-needs-home-screen');
  });

  it('says blocked when the permission was denied', () => {
    expect(deviceState({ ...desktop, permission: 'denied' })).toBe('blocked');
    expect(deviceState({ ...desktop, permission: 'denied', subscribed: true, known: true })).toBe('blocked');
  });

  it('is on only when the server knows this subscription', () => {
    expect(deviceState({ ...desktop, permission: 'granted', subscribed: true, known: true })).toBe('on');
    // Unknown or stale on the server: turn it on again.
    expect(deviceState({ ...desktop, permission: 'granted', subscribed: true, known: false })).toBe('off');
    expect(deviceState({ ...desktop, permission: 'granted', subscribed: false, known: false })).toBe('off');
  });

  it('says unsupported on a desktop browser without push', () => {
    expect(deviceState({ ...desktop, supported: false })).toBe('unsupported');
  });

  it('names the platform in the Home Screen hint', () => {
    expect(deviceStateText('ios-needs-home-screen', 'Acme')).toBe('Add Acme to the Home Screen, then open it from there.');
  });
});

describe('deviceLabel', () => {
  it('names the browser and the system', () => {
    expect(deviceLabel(UA.chromeMac)).toBe('Chrome on macOS');
    expect(deviceLabel(UA.iphone)).toBe('Safari on iOS');
    expect(deviceLabel(UA.ipadAsMac, 5)).toBe('Safari on iPadOS');
    expect(deviceLabel(UA.edgeWindows)).toBe('Edge on Windows');
    expect(deviceLabel(UA.firefoxLinux)).toBe('Firefox on Linux');
    expect(deviceLabel(UA.chromeAndroid)).toBe('Chrome on Android');
    expect(deviceLabel(UA.chromeIphone)).toBe('Chrome on iOS');
    expect(deviceLabel('')).toBe('Browser');
  });
});

describe('base64UrlToUint8Array', () => {
  it('decodes base64url without padding', () => {
    expect([...base64UrlToUint8Array('AQID')]).toEqual([1, 2, 3]);
    expect([...base64UrlToUint8Array('-_8')]).toEqual([251, 255]);
    expect([...base64UrlToUint8Array('AQ')]).toEqual([1]);
    expect(base64UrlToUint8Array('')).toHaveLength(0);
  });

  it('decodes a 65-byte server key', () => {
    const raw = new Uint8Array(65).map((_, i) => (i * 7) % 256);
    const encoded = Buffer.from(raw).toString('base64url');
    expect([...base64UrlToUint8Array(encoded)]).toEqual([...raw]);
  });

  it('compares a subscription key with the server key', () => {
    const key = base64UrlToUint8Array('AQID');
    expect(sameKey(new Uint8Array([1, 2, 3]).buffer, key)).toBe(true);
    expect(sameKey(new Uint8Array([1, 2, 4]).buffer, key)).toBe(false);
    expect(sameKey(null, key)).toBe(false);
  });
});
