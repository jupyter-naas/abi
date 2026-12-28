// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import type { Login, LoginList } from '@/lib/agent-logins';
import { BY_ORDER, credentialChoices, credentialToSend, runsOnText, usageWaitText } from './credential';
import type { AgentProfile } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const PROFILE: AgentProfile = {
  id: 'claude-code',
  name: 'Claude Code',
  description: null,
  program: 'claude-code',
  model: 'claude-sonnet-5',
  builtin: true,
  workspace_id: null,
  usable: true,
  model_offered: true,
  logins: ['claude_code_token'],
  login_only: false,
};

function login(id: string, name: string, state: Login['state'] = 'ok'): Login {
  return {
    id,
    kind: 'claude_code_token',
    kind_label: 'Claude subscription',
    name,
    state,
    created_at: '2026-12-09T00:00:00Z',
    updated_at: '2026-12-09T00:00:00Z',
    token_set_at: '2026-12-09T00:00:00Z',
    acknowledgement_version: 1,
    out_until: null,
    usage: null,
    usage_available: true,
    usage_checked_at: null,
  };
}

function list(logins: Login[], order: string[] = []): LoginList {
  return {
    logins,
    orders: { claude_code_token: order },
    kinds: { claude_code_token: 'Claude subscription' },
    acknowledgement: { version: 1, text: '' },
  };
}

describe('the credential of a start', () => {
  it('offers the order, each own login by name in its order, and the organisation key', () => {
    const logins = list([login('a', 'Home'), login('b', 'Work')], ['b', 'organisation', 'a']);
    expect(credentialChoices(PROFILE, logins, true)).toEqual([
      { value: BY_ORDER, label: 'Your order (Account › Logins)', disabled: false },
      { value: 'b', label: 'Work', disabled: false },
      { value: 'a', label: 'Home', disabled: false },
      { value: 'organisation', label: 'Organisation key', disabled: false },
    ]);
  });

  it('has no organisation key for a profile that runs on a login only', () => {
    const choices = credentialChoices({ ...PROFILE, login_only: true }, list([login('a', 'Home')]), true);
    expect(choices.map((c) => c.value)).toEqual([BY_ORDER, 'a']);
  });

  it('shows a login that cannot run with its state, and does not let it be picked', () => {
    const choices = credentialChoices(PROFILE, list([login('a', 'Home', 'rejected'), login('b', 'Out', 'out')]), true);
    expect(choices[1]).toEqual({ value: 'a', label: 'Home (Token rejected)', disabled: true });
    expect(choices[2]).toEqual({ value: 'b', label: 'Out (Out of usage)', disabled: false });
    expect(credentialToSend('a', choices)).toBeUndefined();
    expect(credentialToSend('b', choices)).toBe('b');
  });

  it('offers nothing with no login, a profile that takes none, or a machine', () => {
    expect(credentialChoices(PROFILE, list([]), true)).toEqual([]);
    expect(credentialChoices(PROFILE, null, true)).toEqual([]);
    expect(credentialChoices({ ...PROFILE, logins: [] }, list([login('a', 'Home')]), true)).toEqual([]);
    expect(credentialChoices(PROFILE, list([login('a', 'Home')]), false)).toEqual([]);
  });

  it('sends nothing for the order', () => {
    const choices = credentialChoices(PROFILE, list([login('a', 'Home')]), true);
    expect(credentialToSend(BY_ORDER, choices)).toBeUndefined();
    expect(credentialToSend('organisation', choices)).toBe('organisation');
    expect(credentialToSend('gone', choices)).toBeUndefined();
  });
});

describe('the credential of a session, on its page', () => {
  it('names the login it runs on, or the organisation key', () => {
    const logins = list([login('l-1', 'Work'), login('l-2', 'Home')]);
    expect(runsOnText('l-2', logins)).toBe('Runs on Home');
    expect(runsOnText('organisation', logins)).toBe('Runs on the organisation key');
    // A list that could not be read, or a login removed since: no name.
    expect(runsOnText('l-3', logins)).toBe('Runs on one of your logins');
    expect(runsOnText('l-1', null)).toBe('Runs on one of your logins');
    expect(runsOnText(null, logins)).toBeNull();
    expect(runsOnText(undefined, logins)).toBeNull();
  });

  it('says until when a session waits for a usage limit', () => {
    const now = Date.parse('2026-12-09T12:00:00Z');
    const text = usageWaitText('2026-12-09T14:30:00Z', now);
    expect(text).toMatch(/^Usage limit until .+: it continues by itself in 2 h 30 min$/);
    expect(usageWaitText('2026-12-09T11:00:00Z', now)).toMatch(/: it continues now$/);
    expect(usageWaitText(null, now)).toBeNull();
    expect(usageWaitText(undefined, now)).toBeNull();
  });
});
