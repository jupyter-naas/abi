// @vitest-environment jsdom
import { createElement } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { renderWithIntl, testText } from '@/i18n/testing';
import { type Login, ORGANISATION } from '@/lib/agent-logins';
import {
  AddLoginForm,
  LoginsTable,
  NO_USAGE,
  OrderPanel,
  SETUP_INSTRUCTION,
} from './logins-view';

const NOW = Date.parse('2026-12-07T12:00:00Z');

const login = (over: Partial<Login> = {}): Login => ({
  id: 'l-1',
  kind: 'claude_code_token',
  kind_label: 'Claude subscription',
  name: 'Work',
  state: 'ok',
  created_at: '2026-12-07T10:00:00Z',
  updated_at: '2026-12-07T10:00:00Z',
  token_set_at: '2026-12-07T10:00:00Z',
  acknowledgement_version: 1,
  out_until: null,
  usage: {
    read_at: '2026-12-07T11:55:00Z',
    windows: [
      { name: 'five_hour', utilization: 42.4, resets_at: '2026-12-07T15:05:00Z' },
      { name: 'seven_day', utilization: 7, resets_at: '2026-12-10T16:00:00Z' },
    ],
    extra_usage: true,
  },
  usage_available: true,
  usage_checked_at: '2026-12-07T11:55:00Z',
  ...over,
});

const noop = vi.fn();
/** The input tag named ``name``, whatever the order of its attributes. */
const input = (html: string, name: string) => html.match(new RegExp(`<input[^>]*name="${name}"[^>]*>`))?.[0] ?? '';
const table = (logins: Login[], over: Record<string, unknown> = {}) =>
  renderWithIntl(
    createElement(LoginsTable, {
      logins,
      editing: null,
      confirmingId: null,
      busyId: null,
      onEdit: noop,
      onAskRemove: noop,
      onCancelRemove: noop,
      onRemove: noop,
      onRefresh: noop,
      onRename: noop,
      onReplace: noop,
      now: NOW,
      ...over,
    }),
  );

describe('LoginsTable', () => {
  it('says so when there are no logins', () => {
    expect(table([])).toContain('No logins yet');
  });

  it('lists the name, the kind, the state, each window with its reset, extra usage and the age', () => {
    const html = table([login()]);
    for (const text of [
      'Work',
      'Claude subscription',
      'Ready',
      'Five-hour',
      '42%',
      'resets in 3 h 5 min',
      'Weekly',
      '7%',
      'resets in 3 d 4 h',
      'Extra usage on',
      'read 5 min ago',
    ]) {
      expect(html).toContain(text);
    }
  });

  it('says when the token cannot read its usage', () => {
    expect(table([login({ usage: null, usage_available: false })])).toContain(testText()(NO_USAGE));
  });

  it('names each state in words', () => {
    expect(table([login({ state: 'rejected' })])).toContain('Token rejected');
    expect(table([login({ state: 'unreadable' })])).toContain('Paste the token again');
    expect(table([login({ state: 'out' })])).toContain('Out of usage');
  });

  it('shows a login at its usage limit as out until its reset, and ready once it has come', () => {
    const out = table([login({ state: 'out', out_until: '2026-12-07T15:05:00Z' })]);
    expect(out).toContain('Out until ');
    expect(out).toContain('(in 3 h 5 min)');
    expect(table([login({ state: 'out', out_until: '2026-12-07T11:00:00Z' })])).toContain('Ready');
  });

  it('asks before a removal', () => {
    const html = table([login()], { confirmingId: 'l-1' });
    expect(html).toContain('Remove this login? Its token is deleted.');
    expect(html).toContain('Keep');
  });

  it('replaces a token in a password field that is not filled in by the browser', () => {
    const html = table([login()], { editing: { id: 'l-1', what: 'replace' } });
    const token = input(html, 'token');
    expect(token).toContain('type="password"');
    expect(token).toContain('autoComplete="off"');
    expect(token).not.toContain('value=');
  });
});

describe('AddLoginForm', () => {
  const html = renderWithIntl(
    createElement(AddLoginForm, {
      acknowledgement: { version: 1, text: 'The text to confirm.' },
      busy: false,
      onAdd: noop,
      onCancel: noop,
    }),
  );

  it('says that the next agents of a task use the login too', () => {
    expect(html).toContain('the next agents use this login too');
  });

  it('gives the instruction, the text to confirm and its checkbox', () => {
    expect(html).toContain(testText()(SETUP_INSTRUCTION));
    expect(html).toContain('The text to confirm.');
    const box = input(html, 'acknowledged');
    expect(box).toContain('type="checkbox"');
    expect(box).toContain('required');
  });

  it('takes the token in a password field with no autocomplete and no value', () => {
    const token = input(html, 'token');
    expect(token).toContain('type="password"');
    expect(token).toContain('autoComplete="off"');
    expect(token).not.toContain('value=');
    expect(html).toMatch(/<form[^>]*autoComplete="off"/);
  });
});

describe('OrderPanel', () => {
  const panel = (entries: string[]) =>
    renderWithIntl(
      createElement(OrderPanel, {
        entries,
        logins: [login(), login({ id: 'l-2', name: 'Home' })],
        busy: false,
        onMove: noop,
        onOrganisation: noop,
      }),
    );

  it('lists the logins by name and the organisation key, with moves', () => {
    const html = panel(['l-2', ORGANISATION, 'l-1']);
    expect(html.indexOf('Home')).toBeLessThan(html.indexOf('Organisation key'));
    expect(html.indexOf('Organisation key')).toBeLessThan(html.indexOf('Work'));
    expect(html).toContain('Move Home down');
    expect(html).toContain('Remove &quot;Organisation key&quot;');
  });

  it('offers to add the organisation key when it is not there', () => {
    expect(panel(['l-1'])).toContain('Add &quot;Organisation key&quot;');
  });
});
