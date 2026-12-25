import { createElement } from 'react';
import { describe, expect, it } from 'vitest';
import { renderWithIntl } from '@/i18n/testing';
import { EmbedBody } from './embed-body';
import { toRecord, toTenantRecord, type AppInfo } from './types';

const manifest = (over: Partial<AppInfo> = {}): AppInfo => ({
  module_path: 'acme.tools', app_name: 'tool', app_id: 'acme.tools:tool', category: 'application',
  name: 'Tool', description: '', url: 'https://tool.example.com', installed: true, enabled: true, ...over,
});

const body = (app: AppInfo, embedUrl: string | null = app.url ?? null) =>
  renderWithIntl(createElement(EmbedBody, {
    record: toRecord(app), embedUrl, error: null, onRetry: () => {}, reloadKey: 0, iframeRef: { current: null },
  }));

describe('the body of an opened app', () => {
  it('shows the Open button and no iframe for a new-tab app', () => {
    const html = body(manifest({ open_in: 'new_tab' }));
    expect(html).not.toContain('<iframe');
    expect(html).toContain('This app opens in its own tab');
    expect(html).toContain('href="https://tool.example.com"');
    expect(html).toContain('target="_blank"');
    expect(html).toContain('Open Tool');
  });

  it('frames an app that says embed, says nothing, or says something unknown', () => {
    for (const open_in of ['embed', undefined, 'window'] as AppInfo['open_in'][]) {
      const html = body(manifest({ open_in }));
      expect(html).toContain('<iframe');
      expect(html).toContain('src="https://tool.example.com"');
      expect(html).not.toContain('Open Tool');
    }
  });

  it('waits for the address before offering a new-tab app', () => {
    const html = body(manifest({ open_in: 'new_tab' }), null);
    expect(html).not.toContain('<iframe');
    expect(html).not.toContain('Open Tool');
  });
});

describe('the portal sign-in of a record', () => {
  it('is only what the API says, never for an external app of the organization', () => {
    expect(toRecord(manifest({ portal_sign_in: true })).portalSignIn).toBe(true);
    expect(toRecord(manifest()).portalSignIn).toBe(false);
    const external = toTenantRecord({ name: 'Site', url: 'https://site.example.com' });
    expect([external.portalSignIn, external.openIn]).toEqual([false, 'embed']);
  });
});
