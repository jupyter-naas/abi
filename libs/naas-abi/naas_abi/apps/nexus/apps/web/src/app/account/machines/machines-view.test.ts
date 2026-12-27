// @vitest-environment jsdom
import { createElement } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderWithIntl } from '@/i18n/testing';
import type { EnrolCode, Machine } from '@/lib/machines';
import { CodePanel, MachinesTable } from './machines-view';

const NOW = Date.parse('2026-12-02T12:00:00Z');

const machine = (over: Partial<Machine> = {}): Machine => ({
  id: 'm-1',
  owner: 'usr_1',
  name: 'Build box',
  account_id: 'sa_1',
  account_name: 'machine/build-box-abc123',
  subject_prefix: 'abi.node.TOKEN1',
  os: 'linux',
  arch: 'x86_64',
  node_version: '1.0.0',
  direct_allowed: false,
  state: 'active',
  online: false,
  created_at: '2026-12-01T10:00:00Z',
  last_seen_at: null,
  removed_at: null,
  ...over,
});

const noop = vi.fn();
const table = (machines: Machine[], over: Record<string, unknown> = {}) =>
  renderWithIntl(
    createElement(MachinesTable, {
      machines,
      confirmingId: null,
      removingId: null,
      onAskRemove: noop,
      onCancelRemove: noop,
      onRemove: noop,
      now: NOW,
      ...over,
    }),
  );

describe('MachinesTable', () => {
  it('says so when there are no machines', () => {
    expect(table([])).toContain('No machines enrolled yet');
  });

  it('lists the name, the OS, online, last seen, the node version and direct allowed', () => {
    const html = table([
      machine({ online: true, last_seen_at: '2026-12-02T11:59:50Z', direct_allowed: true }),
      machine({ id: 'm-2', name: 'Laptop', os: 'darwin', arch: 'arm64', node_version: '1.2.0' }),
    ]);
    expect(html).toContain('Build box');
    expect(html).toContain('machine/build-box-abc123');
    expect(html).toContain('linux / x86_64');
    expect(html).toContain('darwin / arm64');
    expect(html).toContain('Online');
    expect(html).toContain('Offline');
    expect(html).toContain('Just now');
    expect(html).toContain('Never');
    expect(html).toContain('1.2.0');
    expect(html).toContain('Allowed');
  });

  it('asks before removing, then removes the one asked about', () => {
    const asking = table([machine(), machine({ id: 'm-2', name: 'Other' })], { confirmingId: 'm-1' });
    expect(asking.match(/Remove this machine\?/g)).toHaveLength(1);
    expect(asking).toContain('aria-label="Remove machine Other"');
    expect(asking).not.toContain('aria-label="Remove machine Build box"');
    expect(table([machine()], { confirmingId: 'm-1', removingId: 'm-1' })).toContain('Removing…');
  });
});

describe('CodePanel', () => {
  const code: EnrolCode = {
    code: 'ACDE-FGHJ',
    expires_at: '2026-12-02T12:10:00Z',
    api_url: 'https://api.example.com/',
  };
  const panel = (left: string | null) =>
    renderWithIntl(
      createElement(CodePanel, { code, timeLeft: left, copied: false, onCopy: noop, onDismiss: noop }),
    );

  it('shows the code, its time left and the three commands', () => {
    const html = panel('9:59');
    expect(html).toContain('ACDE-FGHJ');
    expect(html).toContain('9:59');
    expect(html).toContain('pipx install &#x27;naas-abi-sdk[node]&#x27;');
    expect(html).toContain('abi-node enrol https://api.example.com --code ACDE-FGHJ');
    expect(html).toContain('abi-node up');
  });

  it('says when the code expired', () => {
    expect(panel(null)).toContain('This code expired: make another.');
  });
});
